import argparse, json, re, math, hashlib
import pymupdf as fitz
from pathlib import Path
from collections import Counter
args = argparse.ArgumentParser(description="Replay fictional PDF passage rankings")
args.add_argument("--output-dir", type=Path, required=True)
ROOT = args.parse_args().output_dir
ROOT.mkdir(parents=True, exist_ok=False)
CASES=[
("venue", "Where should people go if they arrive without a booking?",
["A booking can be amended at the Market Hall reservations desk.",
"Anyone whose name is absent from the list should report to the glass annex behind Cedar Library.",
"The town publishes booking information online but does not take payments."], [2]),
("proxy", "Can I send someone else to collect my copy?",
["Printed copies remain available to collect throughout June.",
"A named representative may pick up the decision on production of a signed note from the applicant.",
"Do not send attachments to the planning inbox."], [2]),
("rain", "What happens to the outdoor session if it rains?",
["Volunteers should bring rain protection for the outdoor session.",
"In wet weather the demonstration moves into the coach house; the start stays the same.",
"The orchard may be slippery after overnight rain."], [2]),
("order", "Which arrives first, the acknowledgement or the permit?",
["The permit and acknowledgement use the same reference number.",
"Staff send an initial receipt before the licence is issued.",
"Check the reference number before forwarding the permit."], [2]),
("dispute", "Is the north entrance open to visitors on Saturday?",
["The estate bulletin states: the north entrance is open to visitors this Saturday.",
"The access notice states: the north entrance is closed to visitors this Saturday.",
"Visitor badges may be returned by post on weekdays."], [1,2]),
("unknown", "Who pays the replacement fee for a damaged badge?",
["A damaged badge may be replaced at reception.",
"The badge replacement fee is printed on the payment slip.",
"The original enrolment is paid for by the host organisation."], []),
]
STOP=set("a an the does do to of at or in on for with should is my i can what who if they it how which".split())
def words(s): return [x for x in re.findall("[a-z]+",s.lower()) if x not in STOP]
def score(q, pages, bm):
    docs=[words(p) for p in pages]; q=set(words(q))
    avg=sum(map(len,docs))/len(docs); out=[]
    for i,d in enumerate(docs):
        counts=Counter(d)
        def weight(t):
            df=sum(t in x for x in docs)
            return math.log1p((len(docs)-df+.5)/(df+.5))*counts[t]*2.2/(counts[t]+1.2*(.25+.75*len(d)/avg))
        out.append((sum(weight(t) for t in sorted(q)) if bm else len(q & counts.keys()),i+1))
    return [i for _,i in sorted(out,key=lambda x:(-x[0],x[1]))]
records=[]
for name,q,source,gold in CASES:
    pdf=ROOT/(name+".pdf")
    with fitz.open() as d:
        for p in source: d.new_page(width=720,height=210).insert_text((35,70),p,fontsize=11)
        d.save(pdf,no_new_id=True)
    with fitz.open(pdf) as d: pages=[p.get_text().strip() for p in d]
    assert pages==source,(name,pages)
    spans=[dict(page=i,start=0,end=len(pages[i-1]),quote=pages[i-1]) for i in gold]
    records.append(dict(case=name,pdf_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),question=q,gold=spans,overlap=score(q,pages,False),bm25=score(q,pages,True)))
info={}
for m in ('overlap','bm25'):
    supported=[r for r in records if r['gold']]
    info[m]={f'all_gold_at_{k}':sum({s['page'] for s in r['gold']}<=set(r[m][:k]) for r in supported) for k in (1,2,3)}
    info[m]['supported_or_conflict_cases']=len(supported)
(ROOT/'results.json').write_text(json.dumps(dict(cases=records,metrics=info),indent=2)+'\n',encoding='utf-8')
print(json.dumps(info))
