"""Preserve V3.1 export behavior except for proven candidate ambiguity.

One unchanged CPU reader session. Bounded diagnostic clause passes can withhold
a sole answer, never invent or replace a candidate or its cited source.
"""
from dataclasses import dataclass
from datetime import date
import re
import unicodedata

from ._trained_reader_v3 import Candidate, order, sigmoid
from ._typed_scope_words_v6 import _words, _root
from ._conservative_guard_v31 import EXPLICIT_MISSING

MAX_ALTERNATES = 5
TIME_VALUE = re.compile(
    r"(?<!\w)(\d{1,2})(?::(\d{2}))?\s*"
    r"(a\.?\s?m\.?|p\.?\s?m\.?)?(?:\s*(UTC|GMT|IST|CET|EST|PST))?(?!\w)",re.I)
MONTH_NAMES="january february march april may june july august september october november december".split()
MONTH_INDEX={k:i+1 for i,m in enumerate(MONTH_NAMES) for k in (m,m[:3])}
MONTHS="|".join(sorted(MONTH_INDEX,key=len,reverse=True))
DATE_VALUE=re.compile(rf"(?<!\w)(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTHS})(?:\s+(\d{{4}}))?\b",re.I)
WEEKDAY=re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",re.I)
ISO_DATE=re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
PLACE_VALUE=re.compile(r"(?<!\w)(?:[A-Z][a-z][\w’'-]*)(?:[ -][A-Z0-9][\w’'-]*){0,5}",re.UNICODE)
SPLIT_CLAUSE=re.compile(r";\s*|[?!](?=\s)|(?<!\b[AaPp])(?<!\.[Mm])\.(?=\s+[A-Z])")
LINE_BREAK=re.compile(r"[\r\n]+")
NON_ASSERTION=re.compile(r"\b(?:hypothetical|former|previous|superseded|draft|proposed|example|original|cancelled|obsolete|"
                         r"not\s+yet\s+announced|to be (?:confirmed|announced|decided)|pending|rather than|"
                         r"could meet|might meet|would meet|no longer)\b",re.I)
MODIFIERS=(
 ("morning","afternoon","evening","overnight"),("weekday","weekend"),
 ("staff","volunteer","participant","visitor","apprentice","mentor","trainee","supervisor","instructor","student","parent","guest","employee","adult","child","member"),
 ("onsite","online"),("outdoor","indoor"),("north","south","east","west"),
)
PREDICATE = {
 "place": (("meet","venue","place","locat","held","host","gather","conven","assemble","check-in","checkin","report","room","hall","building","site"),),
 "clock": (("start","beg","open","launch","commenc","depart","first"),
           ("close","finish","end","deadline","expir","cutoff","last"),
           ("arriv","reach","report","check-in")),
 "calendar": (("start","beg","open","launch","commenc","depart","first"),
              ("close","finish","end","deadline","expir","cutoff","last"),
              ("arriv","reach","report","check-in")),
}
STOP = set(("where when what which who does do did should will would could can may at by on in to of the a an "
            "for from unless about please tell is are was were has have had be being held take taking "
            "place happens happen located location venue day time date scheduled stated printed "
            "notice document pdf updated new old use happen meet rooms took occur "
            "between any and as it this listed start end begin begins close opening "
            "start starts closes close opening closing that there schedule lists location").split())


@dataclass(frozen=True)
class Scope:
    kind: str
    anchors: frozenset
    groups: frozenset


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    text: str
    line: int


def tokens(text):
    return {_root(w) for w in _words(text)}


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC",text).casefold().strip(" .,;:!-").split())


def kinds(text,kind):
    keys=tokens(text)
    return frozenset(i for i,p in enumerate(PREDICATE[kind]) if any(w.startswith(k) for w in keys for k in p))


def plan(question):
    q=normalize(question)
    if q.startswith(("where ","what place ","what venue ","which hall ","which room ","which venue ")):
        k="place"
    elif q.startswith(("what time ","at what time ")):
        k="clock"
    elif q.startswith(("what date ","which date ","on what date ","what day ","on what day ")):
        k="calendar"
    elif q.startswith("when "):
        k="generic"
    else:
        return None
    roots=tokens(q); anchors=frozenset(w for w in roots if w not in STOP and len(w)>1)
    return Scope(k,anchors,kinds(q,"clock" if k=="generic" else k))


def segmentize(text):
    cursor=0
    for i,m in enumerate([*LINE_BREAK.finditer(text),None]):
        line_end=m.start() if m else len(text)
        line=text[cursor:line_end];last=0
        for match in SPLIT_CLAUSE.finditer(line):
            end=match.end()
            yield Segment(cursor+last,cursor+end,line[last:end],i)
            last=end
        yield Segment(cursor+last,line_end,line[last:],i)
        if m:cursor=m.end()


def concrete(text,kind):
    """Return (start,end,canonical literal value), no invented dates."""
    if kind in ("clock","generic"):
        for m in TIME_VALUE.finditer(text):
            hour,mm,ampm,z=m.groups()
            if mm is None and ampm is None:continue
            h,mi=int(hour),int(mm or "0")
            if mi>=60:continue
            if ampm:
                if not 1<=h<=12:continue
                h=h%12+(12 if ampm.lower().startswith("p") else 0)
            if h>=24:continue
            if h<10 and len(hour)==1 and ampm is None:
                # Explicit colon still denotes clock time; no locale guess.
                pass
            zone=(z or "").upper()
            if zone=="GMT":zone="UTC"
            yield m.start(),m.end(),("clock",h,mi,zone)
    if kind in ("calendar","generic"):
        for m in DATE_VALUE.finditer(text):
            d,mon,y=m.groups()
            try:
                checked=date(int(y or 2000),MONTH_INDEX[mon.casefold()],int(d))
            except ValueError:
                continue
            yield m.start(),m.end(),("calendar", int(y or 0),checked.month,checked.day)
        for m in ISO_DATE.finditer(text):
            try: checked=date(*map(int,m.groups()))
            except ValueError:continue
            yield m.start(),m.end(),("calendar",checked.year,checked.month,checked.day)
        for m in WEEKDAY.finditer(text):
            yield m.start(),m.end(),("weekday",m[1].casefold())
    if kind=="place":
        for m in PLACE_VALUE.finditer(text):
            value=normalize(m.group())
            if len(value.split())>=2 and value.split()[0] in ("the","at","in","on","near"):
                value=" ".join(value.split()[1:])
            if value:
                yield m.start(),m.end(),("place",value)


def compatible(expected,other):
    if expected[0]!=other[0]:return False
    if expected[0]=="clock" and bool(expected[3])!=bool(other[3]):return False
    if expected[0]=="clock" and expected[3]!=other[3]:return False
    if expected[0]=="calendar" and bool(expected[1])!=bool(other[1]):return False
    return True


def best_value(segment,start,end,kind):
    options=[]
    for a,b,value in concrete(segment.text,kind):
        x,y=segment.start+a,segment.start+b
        overlap=min(end,y)-max(start,x)
        if overlap>0:
            options.append((overlap,-abs(start-x)-abs(end-y),y-x,value))
    return max(options)[-1] if options else None


def ratio(a,b):
    return len(a&b)/max(1,len(a))


def jul(a,b):
    return len(a&b)/max(1,len(a|b))


def lexical_scope(scope,baseline,other):
    b=tokens(baseline); o=tokens(other)
    if EXPLICIT_MISSING.search(other) or NON_ASSERTION.search(other):
        return False
    # Don't infer conflict across disjoint role/period qualifiers.
    for group in MODIFIERS:
        attrs=frozenset(group)
        if b&attrs and o&attrs and b&attrs!=o&attrs:
            return False
        relevant=scope.anchors&attrs
        if relevant and not relevant<=o:
            return False
    # Opposite action pairs (“opens” vs “closes”) aren't contradictions.
    k=scope.kind if scope.kind!="generic" else "clock"
    predicate=kinds(other,k); b_pred=kinds(baseline,k)
    if scope.groups and predicate and not scope.groups&predicate:
        return False
    if b_pred and predicate and not b_pred&predicate:
        return False
    if not scope.anchors or not scope.anchors&o:
        return False
    # At least half of question terms and at least half of the terms that made
    # the original clause relevant; this isn't a blanket subject-equivalence claim.
    return ratio(scope.anchors,o)>=.5 and ratio(scope.anchors&b,o)>=.5


def alternate_cand(reader,q,part):
    layout=reader.layout(q,[{"id":"clause","text":part.text}])
    if not layout or len(layout[0][1])!=1:
        return None
    hits=reader.score(part.text,layout[0][1][0],[])
    if not hits:return None
    c=max(hits,key=order)
    return Candidate(c.quote,c.start+part.start,c.end+part.start,c.margin,c.token_count)


def take_features(q,scope,source,base_value,other,c,value):
    b=tokens(source.text); a=tokens(other.text)
    k=scope.kind if scope.kind!="generic" else "clock"
    shared=scope.anchors&b
    return (1.,c.margin/8.,ratio(scope.anchors,a),ratio(shared,a),jul(b,a),
            float(bool(kinds(source.text,k)&kinds(other.text,k))),
            float(source.line==other.line),float(value[0]=="place"),
            min(1.,len(a)/20.),float(bool(kinds(other.text,k)&scope.groups)),
            ratio({w for w in shared if len(w)>5},a))


def collect(reader,row,pred,*,loose=False):
    if pred["status"]!="answer" or len(pred["citations"])!=1 or len(row["documents"])!=1:
        return None
    scope=plan(row["question"])
    if scope is None:return None
    citation=pred["citations"][0]; doc=row["documents"][0]
    text=doc["text"]
    if doc["id"]!=citation["document_id"] or text[citation["start"]:citation["end"]]!=citation["quote"]:
        return ("unstable",[])
    pieces=list(segmentize(text))
    loc=[p for p in pieces if p.start<=citation["start"]<citation["end"]<=p.end]
    if len(loc)!=1:return None
    source=loc[0]
    base=best_value(source,citation["start"],citation["end"],scope.kind)
    if base is None:return None
    others=[]
    for p in pieces:
        if p==source or not p.text.strip():continue
        if not lexical_scope(scope,source.text,p.text):continue
        if not any(compatible(base,v) and v!=base for _,_,v in concrete(p.text,scope.kind)):
            continue
        others.append(p)
    if len(others)>MAX_ALTERNATES:
        return ("budget",[])
    points=[]
    for p in others:
        c=alternate_cand(reader,row["question"],p)
        if c is None:
            if not loose:return ("unstable",[])
            continue
        value=best_value(p,c.start,c.end,scope.kind)
        if value is None or value==base or not compatible(base,value):
            continue
        # The typed span remains exactly where the model saw it.
        if c.quote!=text[c.start:c.end]:return ("unstable",[])
        points.append((take_features(row["question"],scope,source,base,p,c,value),c))
    return ("checked",points)


def apply_guard(reader,row,pred,model):
    checked=collect(reader,row,pred)
    if checked is None:return pred
    state,points=checked
    if state in ("budget","unstable") or any(
        sigmoid(sum(a*b for a,b in zip(model["weights"],fp,strict=True)))>=model["threshold"]
        for fp,c in points
    ):
        return {"id":row["id"],"status":"abstain","citations":[]}
    return pred
