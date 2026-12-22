"""Local English-to-Chinese inference using the Argos model's CTranslate2 files."""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
MODEL = ROOT / "data/translation/translate-en_zh-1_9"


def main():
    import ctranslate2
    import sentencepiece

    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(MODEL / "sentencepiece.model"))
    engine = ctranslate2.Translator(str(MODEL / "model"), device="cpu", compute_type="int8",
                                   inter_threads=1, intra_threads=4)

    def translate(text):
        # Keep input within the model's token window and preserve paragraph boundaries.
        pieces = []
        for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
            words = sentence.split()
            part = []
            for word in words:
                candidate = " ".join(part + [word])
                if part and len(tokenizer.encode(candidate)) > 180:
                    pieces.append(" ".join(part))
                    part = []
                part.append(word)
            if part:
                pieces.append(" ".join(part))
        output = []
        for start in range(0, len(pieces), 16):
            tokens = [tokenizer.encode(p, out_type=str) for p in pieces[start:start + 16]]
            results = engine.translate_batch(tokens, beam_size=4, replace_unknowns=True,
                                             no_repeat_ngram_size=3, repetition_penalty=1.1,
                                             max_decoding_length=min(256, max(32, max(map(len, tokens)) * 2 + 16)))
            for result in results:
                text = tokenizer.decode(result.hypotheses[0]).replace("▁", " ")
                output.append(re.sub(r"([^\w\s])\1{3,}", r"\1\1\1", text))
        return " ".join(output)

    for line in sys.stdin:
        try:
            request = json.loads(line)
            result = {"texts": [translate(t) for t in request["texts"]]}
        except Exception as error:
            result = {"error": str(error)}
        print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
