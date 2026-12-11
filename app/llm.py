# -*- coding: utf-8 -*-
"""听写结果自动整理（LLM 后处理）。

设计目标：

1. **复用 DSH 已注册的 API Key**：直接读 ``%USERPROFILE%\\.dsh\\.credentials.yaml``
   的 ``refs``（与 DSH 自己的 credential 解析一致，优先级：继承的环境变量 > refs），
   用户不需要在这个听写工具里再填一遍 key。
2. **只做“整理”**：去口头语/重复、补标点、断句、按词库订正专名；
   不扩写、不总结、不改变原意。
3. **失败绝不吞字**：没 key、超时、断网、HTTP 错、返回空/被截断/明显答非所问时，
   一律原样返回 ASR 原文。听写工具里丢字比“不整理”严重得多。
4. **不打印、不落盘密钥**：只用 logging，且日志里最多出现 key 的前 4 位；
   本模块不写任何文件。

对外接口::

    from app.llm import PostEditor

    editor = PostEditor(cfg, glossary="DeepSeek=>DeepSeek, 托盘=>托盘")
    text = editor.edit(asr_text)      # 失败时 == asr_text

配置字段（都由调用方从 config.json 传入，缺省即可用）::

    llm_enabled    bool    总开关，默认 True（config 里目前默认 False，由设置页打开）
    llm_provider   str     留空 = 自动挑（有 OPENCODE_GO_API_KEY 用 opencode-go，
                           否则有 DEEPSEEK_API_KEY 用 deepseek）；也可写死
                           "opencode-go" | "deepseek"
    llm_model      str     留空 = 按 provider 默认（opencode-go / deepseek-v4.1-flash）
    llm_endpoint   str     留空 = 按 provider 默认：https://opencode.ai/zen/go/v1
                          或 https://api.deepseek.com
    llm_key_ref    str     留空 = 按 provider 默认（OPENCODE_GO_API_KEY / DEEPSEEK_API_KEY）
    llm_timeout    float   ｜秒，默认 8.0（范围 1~30，硬截止）
    llm_style      str     可选的行文风格偏好（如“公文”“口语化”），默认空
    llm_max_tokens int     默认 0 = 按原文长度估算（足以输出等长文本）
    llm_min_chars  int     默认 4；原文不到这么长就不调用（省一次 4 秒往返）
    llm_disable_thinking bool 默认 True = 对 DeepSeek 系模型关闭“思考”，明显更快

打包（PyInstaller ``--noconsole``）下也安全：无 print、无控制台依赖、纯标准库。
"""

from __future__ import annotations

import json
import logging
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

log = logging.getLogger("cetoura.llm")

# ---------------------------------------------------------------------------
# 内置服务商默认值。endpoint / model 都可在 config.json 里覆盖，
# 这里只提供开箱可用的默认组合。
PROVIDERS: dict[str, dict[str, str]] = {
    "opencode-go": {
        "endpoint": "https://opencode.ai/zen/go/v1",
        "key_ref": "OPENCODE_GO_API_KEY",
        "model": "deepseek-v4.1-flash",
    },
    "deepseek": {
        "endpoint": "https://api.deepseek.com",
        "key_ref": "DEEPSEEK_API_KEY",
        "model": "deepseek-v4-flash",
    },
}

# 用户可能手写的 provider 别名
PROVIDER_ALIASES = {
    "opencode": "opencode-go",
    "opencode_go": "opencode-go",
    "opencodego": "opencode-go",
    "deepseek-official": "deepseek",
    "deepseek_api": "deepseek",
    "deepseek-api": "deepseek",
}

USER_AGENT = "cetoura/1.0 (Windows; python-urllib)"

# 系统提示：宁可保守，也不能丢信息 / 答非所问
SYSTEM_PROMPT = """你是一个中文听写文本整理助手。用户用语音输入法说了一段话，语音识别的原始结果可能存在：口头语（呃、啊、嗯、哦、那个、就是说、对吧、然后呢……）、口吃或重复、断句混乱、标点缺失、专有名词同音错字。

你的唯一任务：把这段话整理成可以直接粘贴使用的书面文本。

必须遵守：
1. 只输出整理后的文本本身。不要任何解释、前言、后记，不要加引号，不要加代码块，不要输出“整理后：”“以下是：”之类的标签。
2. 保持原意和全部信息：不得扩写、不得总结、不得省略任何事实、数字、单位、人名、地名、时间、条件。
3. 只允许做这些改动：
   - 删除无意义的语气词、口头禅和停顿词：呃、啊、嗯、哦、唉、那个、就是说、我想想、我看看、嗯对、对吧、然后呢、这个这个……
   - 合并重复的词句（口吃、重复表达，例如“第三部分，哦对，第三部分是……”整理成“第三部分是……”）；
   - 补充标点和断句；
   - 按词库把专有名词改成正确写法，把同音错字按词库订正。
4. 不要翻译、不要改写成更书面的表达、不要替换同义词、不要调整语序（除非为了通顺必须做最小微调）。
5. 如果原文已经通顺，就原样输出（最多补标点）；拿不准时保留原文，绝不能丢信息。

示例（只示范风格，不要照抄内容）：
原文：呃那个，我我觉得这个方案吧，嗯，还得再再改改，对吧。
整理：我觉得这个方案还得再改改。"""


# ---------------------------------------------------------------------------
# DSH 密钥解析
# ---------------------------------------------------------------------------
def dsh_home() -> Path:
    """DSH 用户目录：优先 DSH_HOME，否则 %USERPROFILE%\\.dsh。"""
    env = os.environ.get("DSH_HOME")
    home = Path(env) if env else Path(os.environ.get("USERPROFILE") or Path.home()) / ".dsh"
    return home


_REF_LINE = re.compile(r"^\s+(['\"]?)([A-Za-z_][A-Za-z0-9_.-]*)\1\s*:\s*(.*?)\s*$")


def read_credentials_refs(path: Path | None = None) -> dict[str, str]:
    """读取 ``.credentials.yaml`` 里的 ``refs``（name -> 明文 key）。

    只解析 ``refs:`` 这一段，不依赖 PyYAML（打包后少一个依赖），
    也刻意不碰 ``records:``。文件缺失/格式异常时返回空 dict。
    """
    target = Path(path) if path is not None else dsh_home() / ".credentials.yaml"
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    refs: dict[str, str] = {}
    in_refs = False
    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line[:1].isspace():  # 顶层键：refs / records / version
            in_refs = stripped.split(":", 1)[0].strip() == "refs"
            continue
        if not in_refs:
            continue
        match = _REF_LINE.match(line)
        if not match:
            continue
        name, value = match.group(2), match.group(3)
        if value[:1] in {"'", '"'} and value[-1:] == value[:1] and len(value) >= 2:
            value = value[1:-1]
        value = value.strip()
        if name and value:
            refs[name] = value
    return refs


def resolve_api_key(ref: str, refs: dict[str, str] | None = None) -> tuple[str, str]:
    """取 key，优先级：进程环境变量 > 本地 .env > DSH 的 .credentials.yaml。

    返回 ``(key, 来源描述)``；找不到时返回 ``("", "")``。
    """
    name = (ref or "").strip()
    if not name:
        return "", ""
    env_value = (os.environ.get(name) or "").strip()
    if env_value:
        return env_value, "环境变量"

    # 其次是本工具自己的 .env（不进 git，用户自己填）
    from . import envfile

    dotenv_value = (envfile.read().get(name) or "").strip()
    if dotenv_value:
        return dotenv_value, ".env"

    # 最后才回落到 DSH 已注册的凭据（装了 DSH 就零配置）
    table = refs if refs is not None else read_credentials_refs()
    value = (table.get(name) or "").strip()
    if value:
        return value, ".credentials.yaml"
    return "", ""


def detect_provider() -> str:
    """``llm_provider`` 留空时自动挑一个：谁有 key 用谁，都有则优先 opencode-go。"""
    refs = read_credentials_refs()
    if resolve_api_key("OPENCODE_GO_API_KEY", refs)[0]:
        return "opencode-go"
    if resolve_api_key("DEEPSEEK_API_KEY", refs)[0]:
        return "deepseek"
    return "opencode-go"


def mask_secret(value: str) -> str:
    """遮蔽密钥，日志里最多显示前 4 位。"""
    value = value or ""
    return f"{value[:4]}…" if len(value) > 4 else ("****" if value else "")


# ---------------------------------------------------------------------------
# 输出清洗 / 合理性检查
# ---------------------------------------------------------------------------
_LABEL_RE = re.compile(
    r"^(?:整理后(?:的文本)?|整理结果|整理：|结果|输出|润色后|最终文本)\s*[:：]\s*"
)
_FENCE_RE = re.compile(r"^```[A-Za-z0-9_-]*\s*\n?(.*?)\n?```$", re.S)
_QUOTE_PAIRS = (("“", "”"), ("「", "」"), ("『", "』"), ('"', '"'), ("'", "'"), ("‘", "’"))
_BAD_PREFIXES = ("整理后", "听写原文", "原文：", "原文:", "以下是", "抱歉", "作为AI", "作为人工智能")

# 模型偶尔会在开头留下“我想想，”这类口水话，这里做一次确定性的兜底清理。
# 只清理语义上确定是填充词的词，且要求后面紧跟逗号/顿号，避免误伤正文。
_LEADING_FILLER_RE = re.compile(
    r"^(?:(?:嗯|呃|噢|那个|我想想|我看看|让我想想|就是说)\s*[，,、]\s*)+"
)


class _TlsRetry(Exception):
    """内部信号：TLS 证书校验失败，值得换“不校验”方式再试一次。"""


def _clean_output(raw: str) -> str:
    """去掉模型常见的“多余表演”：代码块、前后标签、整体引号。"""
    text = (raw or "").strip()
    if not text:
        return ""
    fenced = _FENCE_RE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    text = _LABEL_RE.sub("", text, count=1).strip()
    for left, right in _QUOTE_PAIRS:
        if len(text) >= 2 and text[0] == left and text[-1] == right:
            text = text[1:-1].strip()
            break
    text = _LABEL_RE.sub("", text, count=1).strip()
    text = _LEADING_FILLER_RE.sub("", text, count=1).strip()
    return text


_DIGIT_RE = re.compile(r"\d{2,}")
_LATIN_RE = re.compile(r"[A-Za-z]{4,}")


def _info_lost(source: str, edited: str) -> list[str]:
    """粗查“丢信息”：多位数字/较长英文词必须在整理结果里仍然出现。

    宁可回退原文，也不接受模型顺手删掉数字或名字。中文词的增减交给 prompt 约束，
    这里只做低成本、误报少的硬锚点检查。
    """
    lowered = edited.lower()
    anchors = set(_DIGIT_RE.findall(source)) | set(_LATIN_RE.findall(source))
    return [anchor for anchor in anchors if anchor.lower() not in lowered]


def _plausible(source: str, edited: str) -> bool:
    """长度/格式合理性检查：明显扩写、截断、答非所问时判为不可用。"""
    if not edited:
        return False
    if edited[:20].lstrip().startswith(_BAD_PREFIXES):
        return False
    for marker in ("整理后：", "整理后:", "听写原文", "原文如下"):
        if marker in edited:
            return False
    n_in, n_out = len(source), len(edited)
    # 只允许有限增长（补标点最多再多一点），拒绝解释/扩写
    if n_in > 0 and n_out > int(n_in * 1.6) + 8:
        return False
    if n_in >= 8:
        # 拒绝总结/截断：整理后通常只比原文短一点
        if n_out < int(n_in * 0.34):
            return False
    # 短句被塞成一堆分行说明，基本是答非所问
    if n_in < 120 and edited.count("\n") > source.count("\n") + 3:
        return False
    return True


# ---------------------------------------------------------------------------
class PostEditor:
    """听写文本 LLM 整理器。构造零网络开销；``edit`` 失败一律返回原文。"""

    def __init__(self, cfg: dict | None = None, glossary: str = ""):
        if cfg is None:  # 不传时按工程自己的 config.json 读（方便单独测试/命令行）
            try:
                from . import config as _config

                cfg = _config.load()
            except Exception:  # noqa: BLE001 - 配置坏了也不该影响听写
                cfg = {}
        cfg = cfg or {}
        self.enabled = bool(cfg.get("llm_enabled", True))

        provider = str(cfg.get("llm_provider") or "").strip().lower()
        self.provider_auto = not provider
        if not provider:
            provider = detect_provider()
        route = PROVIDER_ALIASES.get(provider, provider)
        spec = PROVIDERS.get(route, PROVIDERS["opencode-go"])
        self.provider = route
        self.endpoint = str(cfg.get("llm_endpoint") or spec["endpoint"]).strip().rstrip("/")
        self.model = str(cfg.get("llm_model") or spec["model"]).strip()
        self.key_ref = str(cfg.get("llm_key_ref") or spec["key_ref"]).strip()

        try:
            timeout = float(cfg.get("llm_timeout") or 8.0)
        except (TypeError, ValueError):
            timeout = 8.0
        self.timeout = min(max(timeout, 1.0), 30.0)

        try:
            self.max_tokens = int(cfg.get("llm_max_tokens") or 0)
        except (TypeError, ValueError):
            self.max_tokens = 0
        try:
            self.min_chars = int(cfg.get("llm_min_chars") or 4)
        except (TypeError, ValueError):
            self.min_chars = 4
        self.min_chars = max(2, self.min_chars)  # 太短的话不值得等一次网络往返

        self.glossary = (glossary or "").strip()
        # 可选的风格偏好（config 里的 llm_style），只在不改变原意的前提下生效。
        self.style = str(cfg.get("llm_style") or "").strip()[:200]
        # 用户自定义整理要求（config 里的 llm_prompt_custom），追加到系统提示末尾。
        self.custom = str(cfg.get("llm_prompt_custom") or "").strip()[:800]
        # 听写后处理不需要模型“深度思考”；关掉能省 2~5 秒（仅对支持的模型发送）。
        self.disable_thinking = bool(cfg.get("llm_disable_thinking", True))

        self._key: str = ""
        self._key_checked = False
        self._opener: urllib.request.OpenerDirector | None = None
        self._insecure: urllib.request.OpenerDirector | None = None
        self._ssl_insecure = False
        # OpenCode 要求客户端带一个稳定的会话 ID（x-opencode-session），
        # 用于路由与 prompt cache；每次进程启动生成一个即可。
        self.session_id = "vt-" + uuid.uuid4().hex
        try:
            self._ssl_context: ssl.SSLContext | None = ssl.create_default_context()
        except Exception:  # noqa: BLE001 - 旧环境/异常证书库
            self._ssl_context = None

    # -- key ---------------------------------------------------------
    def _resolve_key(self) -> str:
        if self._key_checked:
            return self._key
        self._key_checked = True
        self._key, source = resolve_api_key(self.key_ref)
        if self._key:
            log.debug("LLM 后处理使用 key %s（来源：%s）", mask_secret(self._key), source)
            return self._key
        log.info("LLM 后处理未找到 key（ref=%s），保持原文输出", self.key_ref)
        return ""

    def available(self) -> bool:
        """开关打开且能拿到 key 时为 True（不联网）。"""
        return self.enabled and bool(self._resolve_key())

    # -- prompt ------------------------------------------------------
    def _system_prompt(self) -> str:
        prompt = SYSTEM_PROMPT
        if self.style:
            prompt += ("\n\n额外的行文风格偏好（必须在不改变原意、不丢信息的前提下遵守）："
                       + self.style)
        if self.custom:
            prompt += ("\n\n用户的额外整理要求（同样必须服从“不改原意、不丢信息、只输出整理后文本”"
                       "的硬约束；与本约束冲突时以硬约束优先）：\n" + self.custom)
        return prompt

    def preview_prompts(self, sample: str = "") -> tuple[str, str]:
        """给设置界面展示用的 (系统提示, 用户提示示例)。"""
        return self._system_prompt(), self._user_prompt(sample or "呃那个我想想啊，明天下午三点开会。")

    def _user_prompt(self, text: str) -> str:
        glossary = self.glossary
        if len(glossary) > 1500:  # 词库过长时截断，避免拖慢首字
            glossary = glossary[:1500] + "…"
        if glossary:
            if "=>" in glossary:
                head = ("词库（格式“错误写法/同音写法=>正确写法”；原文出现左侧写法时必须输出"
                        "右侧写法，没有出现过的词不要臆造）：\n")
            else:
                head = ("专有名词正确写法（原文提到这些词但写错/同音/大小写不对时，改成下面的"
                        "写法；原文没提到的不要补进输出）：\n")
            prompt = head + glossary + "\n\n"
        else:
            prompt = "词库：（无）\n\n"
        prompt += "听写原文：\n" + text + "\n\n整理后："
        return prompt

    def _thinking_disabled(self) -> bool:
        """是否显式关闭模型“思考”（听写后处理不需要，开着会白白多几秒）。"""
        if not self.disable_thinking:
            return False
        if self.provider == "deepseek":
            return True
        return "opencode.ai" in self.endpoint and self.model.lower().startswith("deepseek")

    def _payload(self, text: str) -> dict:
        max_tokens = self.max_tokens
        if max_tokens <= 0:
            # 中文约 1 字 ≈ 1 token；给足余量但保持小请求
            max_tokens = min(2048, max(96, len(text) * 2 + 48))
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": self._system_prompt()},
                {"role": "user", "content": self._user_prompt(text)},
            ],
            "max_tokens": max_tokens,
            "stream": False,
        }
        if self._thinking_disabled():
            payload["thinking"] = {"type": "disabled"}
        return payload

    # -- http --------------------------------------------------------
    def _url(self) -> str:
        if self.endpoint.endswith("/chat/completions"):
            return self.endpoint
        return self.endpoint.rstrip("/") + "/chat/completions"

    def _get_opener(self) -> urllib.request.OpenerDirector:
        if self._opener is None:
            # 强制直连：本机环境变量里有坏代理（curl 因此不可用），
            # 而 api.deepseek.com / opencode.ai 直连正常。
            handlers: list[urllib.request.BaseHandler] = [
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=self._ssl_context),
            ]
            self._opener = urllib.request.build_opener(*handlers)
        return self._opener

    def _insecure_opener(self) -> urllib.request.OpenerDirector:
        """证书链异常时的兜底：不校验 TLS（仅本地个人工具，不传敏感数据）。"""
        if self._insecure is None:
            context = ssl._create_unverified_context()  # noqa: SLF001 - 明确的兜底用途
            self._insecure = urllib.request.build_opener(
                urllib.request.ProxyHandler({}),
                urllib.request.HTTPSHandler(context=context),
            )
        return self._insecure

    @staticmethod
    def _tls_error(exc: BaseException) -> bool:
        if isinstance(exc, ssl.SSLError):
            return True
        reason = getattr(exc, "reason", None)
        return isinstance(reason, ssl.SSLError)

    def _headers(self, key: str) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {key}",
            "User-Agent": USER_AGENT,
        }
        if "opencode.ai" in self.endpoint:
            # 文档要求：稳定会话 ID + 自己的 UA，否则会被拒绝路由。
            headers["x-opencode-session"] = self.session_id
        return headers

    def _post(self, body: bytes, key: str, opener: urllib.request.OpenerDirector) -> str:
        request = urllib.request.Request(
            self._url(),
            data=body,
            method="POST",
            headers=self._headers(key),
        )
        try:
            with opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace").strip().replace("\n", " ")
            except Exception:  # noqa: BLE001
                detail = ""
            # 服务端报错偶尔会回显请求头片段，落日志前先把自己的 key 遮掉。
            if key:
                detail = detail.replace(key, mask_secret(key))
            raise RuntimeError(f"HTTP {exc.code}: {detail[:200]}") from None
        except urllib.error.URLError as exc:
            if self._tls_error(exc):
                raise _TlsRetry() from None
            raise RuntimeError(f"网络错误: {exc.reason}") from None
        return raw.decode("utf-8", "replace")

    def _request(self, body: bytes, key: str) -> str:
        if self._ssl_insecure:  # 已经确认本机证书链有问题，后续直接走不校验通道
            return self._post(body, key, self._insecure_opener())
        try:
            return self._post(body, key, self._get_opener())
        except _TlsRetry:
            log.warning("LLM 接口 TLS 校验失败，改用不校验证书重试一次")
            self._ssl_insecure = True
            return self._post(body, key, self._insecure_opener())

    # -- core --------------------------------------------------------
    def _complete(self, text: str) -> str | None:
        """带硬截止的请求；超时/出错返回 None（调用方回退原文）。"""
        key = self._resolve_key()
        if not key:
            return None
        body = json.dumps(self._payload(text), ensure_ascii=False).encode("utf-8")
        box: dict[str, object] = {}

        def worker() -> None:
            try:
                box["ok"] = self._request(body, key)
            except Exception as exc:  # noqa: BLE001 - 线程内不能抛
                box["err"] = exc

        thread = threading.Thread(target=worker, name="llm-post", daemon=True)
        started = time.monotonic()
        thread.start()
        thread.join(self.timeout)
        if thread.is_alive():
            log.info("LLM 后处理超时（>%.1fs），回退原文", self.timeout)
            return None
        elapsed = time.monotonic() - started
        error = box.get("err")
        if error is not None:
            log.info("LLM 后处理请求失败（%.2fs）：%s，回退原文", elapsed, error)
            return None
        content = box.get("ok")
        if not isinstance(content, str):
            return None
        self._last_elapsed = elapsed
        return content

    @staticmethod
    def _extract_text(raw_body: str) -> str | None:
        try:
            data = json.loads(raw_body)
        except (TypeError, ValueError):
            log.info("LLM 返回不是 JSON，回退原文")
            return None
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            log.info("LLM 返回缺少 choices，回退原文")
            return None
        choice = choices[0] if isinstance(choices[0], dict) else {}
        if choice.get("finish_reason") == "length":
            log.info("LLM 输出被 max_tokens 截断，回退原文")
            return None
        message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        content = message.get("content")
        if isinstance(content, list):  # 极少数兼容层返回分段数组
            content = "".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
        if not isinstance(content, str):
            return None
        return content

    def edit(self, text: str) -> str:
        """返回整理后的文本；任何异常都原样返回 ``text``。"""
        source = text or ""
        if not self.enabled:
            return source
        core = source.strip()
        if len(core) < self.min_chars:
            return source
        raw_body = self._complete(core)
        if raw_body is None:
            return source
        content = self._extract_text(raw_body)
        if content is None:
            return source
        edited = _clean_output(content)
        if not edited:
            log.info("LLM 返回空文本，回退原文")
            return source
        if not _plausible(core, edited):
            log.info("LLM 输出不可信（长度 %.0f→%.0f，格式异常），回退原文",
                     len(core), len(edited))
            return source
        lost = _info_lost(core, edited)
        if lost:
            log.info("LLM 输出疑似丢信息（%s），回退原文", "/".join(lost[:5]))
            return source
        log.info("LLM 整理完成 %.2fs：%d → %d 字",
                 getattr(self, "_last_elapsed", 0.0), len(core), len(edited))
        return edited


# 便于单独调试（全部走 logging，打包成 --noconsole 也不会假设有 stdout）：
#   python -m app.llm "呃那个我想想啊明天下午三点开会"
if __name__ == "__main__":  # pragma: no cover
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sample = sys.argv[1] if len(sys.argv) > 1 else "呃那个我想想啊，明天下午三点，我们开个会吧。"
    app_editor = PostEditor({})
    log.info("可用：%s；provider=%s；model=%s", app_editor.available(),
             app_editor.provider, app_editor.model)
    started = time.monotonic()
    result = app_editor.edit(sample)
    log.info("耗时 %.2fs", time.monotonic() - started)
    log.info("原文：%s", sample)
    log.info("整理：%s", result)
