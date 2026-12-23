"""Filetrans HTTP transport. Never persist signed URLs, policy or credentials."""
import json
import re
import time
import uuid
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from . import envfile, online_asr

MODEL = "qwen-audio-3.1-asr-flash-filetrans"


class MeetingError(Exception):
    pass


class Direct(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, headers=None, data=None, upload=False):
    u = urlsplit(url)
    if u.scheme != "https" or not (u.hostname or "").endswith((".aliyuncs.com", ".aliyun.com")):
        raise MeetingError("无法验证百炼返回的下载或上传域名")
    req = Request(url, data, headers or {})
    with build_opener(Direct()).open(req, timeout=60) as response:
        if not upload:
            return json.load(response)


def upload(policy, audio, length, check):
    boundary = uuid.uuid4().hex
    key = policy["upload_dir"] + "/" + uuid.uuid4().hex + ".wav"
    fields = {"OSSAccessKeyId": policy["oss_access_key_id"], "Signature": policy["signature"],
              "policy": policy["policy"], "x-oss-object-acl": policy["x_oss_object_acl"],
              "x-oss-forbid-overwrite": policy["x_oss_forbid_overwrite"],
              "key": key, "success_action_status": "200"}
    prefix = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                     for k, v in fields.items())
    first = (prefix + f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
             'filename="audio.wav"\r\nContent-Type: audio/wav\r\n\r\n').encode()
    last = f"\r\n--{boundary}--\r\n".encode()

    def stream():
        yield first
        while block := audio.read(262144):
            check()
            yield block
        yield last

    request(policy["upload_host"], {"Content-Type": "multipart/form-data; boundary=" + boundary,
                                    "Content-Length": str(len(first) + length + len(last))},
            stream(), upload=True)
    return "oss://" + key


class Filetrans:
    def __init__(self, profile):
        region = profile.get("region", "北京")
        self.base = envfile.bailian_host(profile.get("workspace", ""), region) + "/api/v1"
        self.policy = ("https://dashscope-intl.aliyuncs.com" if region == "新加坡"
                       else "https://dashscope.aliyuncs.com") + "/api/v1/uploads?action=getPolicy&model=" + MODEL
        key = online_asr.credential(profile)
        if not key:
            raise MeetingError("请先在百炼听写方案中保存对应地域的密钥")
        self.auth = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}

    def submit(self, audio, size, options, check, before_post):
        policy = request(self.policy, self.auth)["data"]
        url = upload(policy, audio, size, check)
        params = {"diarization_enabled": options["people"]}
        if options["words"]:
            params["vocabulary"] = options["words"]
        body = json.dumps({"model": MODEL, "input": {"file_urls": [url]}, "parameters": params}).encode()
        check()
        before_post()  # durable ambiguity fence before the billable request
        return request(self.base + "/services/audio/asr/transcription",
                       {**self.auth, "X-DashScope-Async": "enable",
                        "X-DashScope-OssResourceResolve": "enable"}, body)["output"]["task_id"]

    def result(self, task, check):
        if not re.fullmatch("[a-zA-Z0-9_-]+", task):
            raise MeetingError("任务号无效")
        while True:
            check()
            data = request(self.base + "/tasks/" + task, self.auth)
            out = data["output"]
            if out["task_status"] not in ("PENDING", "RUNNING"):
                break
            for _ in range(30):
                time.sleep(.1)
                check()
        if out["task_status"] != "SUCCEEDED":
            raise MeetingError("远端未成功，请核对控制台任务与费用后再决定是否重新导入")
        check()
        result = out["results"][0]
        if result["subtask_status"] != "SUCCEEDED":
            raise MeetingError("文件转写失败，请核对远端任务")
        doc = request(result["transcription_url"])
        return doc["transcripts"][0]["sentences"], data.get("usage", {})
