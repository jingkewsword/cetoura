"""Compare two local, trusted lexicon implementations on deterministic synthetic text."""
from __future__ import annotations

import argparse
import cProfile
import platform
import random
import re
import statistics
from time import perf_counter_ns

import pypinyin

from app import lexicon as old
from tools import lexicon_candidate as new


def build(mod, lines):
    return mod.Lexicon([old._parse_line(line) for line in lines])


def cases(rounds):
    rng = random.Random(20261215)
    alphabet = "清晨海岸听写冬日天气阳光测试蓝色人工智能语音识别开会整理文件"
    def sample(n):
        return "".join(rng.choices(alphabet, k=n))

    words = [f"Term{i:04}" for i in range(1000)]
    chinese = ["时事", "实事", "事实"] + [chr(0x4e00 + i) + "鲸" for i in range(997)]
    small = words[:24] + chinese[:24] + ["露娜=>卢娜", "Luna|lu na"]
    short = "露娜在实施听写，term0001。" + sample(18)
    for enabled in (False, True):
        yield f"mixed-50-{enabled}", small, enabled, [short] * (rounds + 1)
    yield "short-new", small, False, ["露娜在实施听写，term0001。" + sample(18) for _ in range(rounds + 1)]
    yield "plain-small", words[:50], False, [short] * (rounds + 1)
    text = ("term0999 xterm0999 term0000_天 term0001x。 " * 15)[:500]
    yield "ascii-1000", words, False, [text] * (rounds + 1)
    yield "chinese-1000", chinese, True, ["实施" + (alphabet * 20)[:498]] * (rounds + 1)
    yield "new-1000", chinese, True, ["实施" + sample(498) for _ in range(rounds + 1)]
    yield "dense-1000", chinese, True, ["实施" * 250] * (rounds + 1)
    yield "many-edits", ["时事", "实事", "事实"] * 10, True, ["实施" * 250] * (rounds + 1)


def timing(mod, lines, enabled, texts):
    re.purge()
    lex = build(mod, lines)
    outputs, times = [], []
    for text in texts:
        start = perf_counter_ns()
        result = lex.apply(text, enabled)
        times.append((perf_counter_ns() - start) / 1e6)
        outputs.append(result)
    return outputs, times[0], statistics.median(times[1:])


def differential(old, new):
    rng = random.Random(1215)
    pool = ["鲸尾", "鲸围", "时事", "实施", "事实", "露娜", "Luna", "你好", "你拟", "银行",
            "行走", "x", "İD", "ſs", "KK", "ıd", "SS", "KK", "ID", "c++", "ABC",
            "foo.bar", "FOO", "A_b", "🙂", "AA", "aA", "a-b", "a.b", " ", "，"]
    rules = pool + ["露娜|lu na", "N|lu,na", "鲸尾=>实施", "鲸=>啊", "你你|ni ni",
                    "露娜|shi shi", "ABC|jing wei", "好|ni", "Foo.Bar", "C++", "aa=>A"]
    for i in range(500):
        lines = rng.choices(rules, k=25)
        text = "".join(rng.choices(pool, k=24))
        a, b = build(old, lines), build(new, lines)
        for enabled in (False, True):
            if a.apply(text, enabled) != b.apply(text, enabled):
                raise AssertionError((i, lines, text, enabled))
    print("1000 differential comparisons passed")


def cache_probe(mod):
    rng = random.Random(123)
    lex = build(mod, ["鲸尾", "海岸线", "春夏秋冬"])
    for _ in range(100):
        lex.apply("".join(chr(0x4e00 + rng.randrange(120)) for _ in range(300)), True)
    return len(lex._pinyin_cache) + len(getattr(lex, "_term_pinyin", {}))


def profile_calls(mod, lines, enabled, text):
    lex = build(mod, lines)
    re.purge()
    lex.apply(text, enabled)
    profile = cProfile.Profile()
    profile.runcall(lex.apply, text, enabled)
    calls = {name: 0 for name in ("_replace_ascii", "_is_chinese", "lazy_pinyin")}
    for entry in profile.getstats():
        name = getattr(entry.code, "co_name", None)
        if name in calls:
            calls[name] += entry.callcount
    return calls


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=9)
    parser.add_argument("--profile", action="store_true", help="also count second-call operations")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    print(platform.python_version(), pypinyin.__version__, "rounds", args.rounds)
    differential(old, new)
    print("case chars old_first_ms new_first_ms old_median_ms new_median_ms")
    for name, lines, enabled, texts in cases(args.rounds):
        a, first_a, med_a = timing(old, lines, enabled, texts)
        b, first_b, med_b = timing(new, lines, enabled, texts)
        if a != b:
            raise AssertionError(name)
        print(name, len(texts[0]), *(round(t, 3) for t in (first_a, first_b, med_a, med_b)))
    print("retained pinyin keys after 100 sentences", cache_probe(old), cache_probe(new))
    if args.profile:
        for name, lines, enabled, texts in cases(args.rounds):
            if name in ("ascii-1000", "chinese-1000"):
                for mod in (old, new):
                    print(name, mod.__name__, profile_calls(mod, lines, enabled, texts[0]))


if __name__ == "__main__":
    main()
