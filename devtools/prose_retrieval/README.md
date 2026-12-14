# Fictional prose retrieval benchmark

This isolated six-PDF contrast set measures evidence retrieval, not NoticeBridge
answer correctness. It includes four answerable paraphrases, one disagreement
between two fictional notices, and one question with no supporting evidence.

Run from the checkout with Python 3.11+ and PyMuPDF installed:

```sh
python devtools/prose_retrieval/replay.py --output-dir ./prose-replay
```

Use a new output directory. The script generates six native-text PDFs, verifies
all 18 extracted pages against the authored text, and records the JSON
rankings and exact page/character spans. No network or model is used.

On the frozen contrast set, lexical overlap and BM25 each recovered every
required span in 0/5 cases at rank one, 2/5 at rank two, and 5/5 at rank three.
The no-evidence case is reported but excluded from those denominators:
ranking is not an abstention mechanism. Rank-three coverage here merely reads
all three pages, not evidence selection. These deliberately small and difficult
fixtures do not measure OCR, citation authorization, production retrieval,
genuine document accuracy, or any generalized advantage of one ranker.
