"""Score a fixed set of synthesized utterances without logging transcripts."""

import argparse
from pathlib import Path
import re
from statistics import median
import time
import unicodedata

from .bench_gpu import prepare_work, waveform


def normalize(text):
    return "".join(c for c in text.casefold()
                   if not c.isspace() and not unicodedata.category(c).startswith("P"))


def score(decode, cases):
    missed = []
    missed_terms = []
    total_terms = 0
    timings = []
    for i, (reference, audio) in enumerate(cases, 1):
        start = time.perf_counter()
        result = normalize(decode(audio))
        timings.append(time.perf_counter() - start)
        if result != normalize(reference):
            missed.append(i)
        for term in re.findall(r"[a-zA-Z]+(?: +[a-zA-Z]+)*", reference):
            total_terms += 1
            if normalize(term) not in result:
                missed_terms.append(i)
    print("exact", len(cases)-len(missed), "/", len(cases), "missed rows", missed)
    print("English substring hits", total_terms-len(missed_terms), "/", total_terms,
          "missed rows", missed_terms, "median ms", round(1000*median(timings)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("model", type=Path)
    p.add_argument("folder", type=Path)
    args = p.parse_args()
    prepare_work([args.model])
    import torch
    from .native_asr import FP16
    refs = Path(__file__).with_name("mixed.txt").read_text(encoding="utf8").splitlines()
    cases = [(ref, waveform(args.folder / f"{i}.wav")) for i, ref in enumerate(refs, 1)]
    torch.set_num_threads(4)
    model = FP16(args.model)
    model.decode(cases[0][1])
    score(model.decode, cases)


if __name__ == "__main__":
    main()
