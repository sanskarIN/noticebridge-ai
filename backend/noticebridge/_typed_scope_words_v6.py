"""Unicode token normalization identical to the fitted V6 source."""
import re
import unicodedata
WORDS = re.compile(r"[^\W_]+(?:[’'-][^\W_]+)*", re.UNICODE)

def _words(s):
    return [unicodedata.normalize("NFKC",w.group()).casefold() for w in WORDS.finditer(s)]


def _root(w):
    if len(w)>5 and w.endswith("ies"):
        return w[:-3]+"y"
    if len(w)>4 and w.endswith("s") and not w.endswith(("ss","us","is")):
        return w[:-1]
    return w
