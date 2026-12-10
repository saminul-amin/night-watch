"""Score the parser on tests/independent_corpus.json (written from the spec, not from the parser).

Run: python -m tests.run_independent [--guess] [--verbose]
"""
import json
import sys
from pathlib import Path

from app.parser import _parse_rule, parse_rule


def canon(x):
    """Any undefined.* name is as good as another: both read a missing fact."""
    if isinstance(x, dict):
        return {k: ("undefined" if k == "fact" and isinstance(v, str) and v.startswith("undefined.") else canon(v))
                for k, v in x.items()}
    if isinstance(x, list):
        return [canon(v) for v in x]
    return x


def main():
    guess = "--guess" in sys.argv
    verbose = "--verbose" in sys.argv
    data = json.loads((Path(__file__).parent / "independent_corpus.json").read_text(encoding="utf-8"))
    ok = none = wrong = 0
    for i, item in enumerate(data):
        text, exp = item["text"], item["expected"]
        got = parse_rule(text, guess=guess)
        if got is None:
            none += 1
            if verbose:
                try:
                    _parse_rule(text)
                    why = "?"
                except Exception as exc:  # noqa: BLE001
                    why = str(exc)[:160]
                print(f"[{i}] NONE ({why})\n    {text}")
        elif canon(got) == canon(exp):
            ok += 1
        else:
            wrong += 1
            print(f"[{i}] WRONG\n    {text}\n    got  {json.dumps(got, ensure_ascii=False)}\n    want {json.dumps(exp, ensure_ascii=False)}")
    print(f"\ncorrect {ok}, declined {none}, WRONG {wrong} of {len(data)}")


if __name__ == "__main__":
    main()
