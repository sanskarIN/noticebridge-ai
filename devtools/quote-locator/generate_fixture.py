"""Make synthetic native PDF location review evidence for browser regression tests.

All documents are fictional, with no personally identifying data or genuine
issuer claim. Source PDFs are not used to label production precision or recall.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pymupdf

from noticebridge.quote_candidates_process import run_location_review

HERE=Path(__file__).resolve().parent


def build_pdf(role:str) -> tuple[bytes,list[SimpleNamespace]]:
    doc=pymupdf.open()
    sources=[]
    for page_no in range(1,4):
        page=doc.new_page()
        deadline=f'Fictional {role} university filing deadline on page {page_no}: 25 May 2027.'
        fee=f'Fictional {role} university application fee on page {page_no}: Rs 420.'
        page.insert_text((54,96),deadline)
        page.insert_text((54,166),fee)
        sources.extend([
            SimpleNamespace(document_id=role,page=page_no,text=deadline,
                bbox=(54.,310.,430.,329.),page_width=595.,page_height=842.,
                page_rotation=0,extraction_method='native'),
            SimpleNamespace(document_id=role,page=page_no,text=fee,
                bbox=(54.,355.,440.,374.),page_width=595.,page_height=842.,
                page_rotation=0,extraction_method='native'),
        ])
    contents=doc.tobytes()
    doc.close()
    return contents,sources


def main()->None:
    a,old=build_pdf('original')
    b,new=build_pdf('revised')
    report=SimpleNamespace(documents=[
        SimpleNamespace(id='original',sha256=hashlib.sha256(a).hexdigest(),page_count=3),
        SimpleNamespace(id='revised',sha256=hashlib.sha256(b).hexdigest(),page_count=3),
    ],findings=[SimpleNamespace(original=old[i],revised=new[i],
                               supporting_evidence=[]) for i in range(len(old))])
    result=run_location_review(report,original=a,revised=b,nearby=1,maximum=4)
    (HERE/'original.pdf').write_bytes(a)
    (HERE/'revised.pdf').write_bytes(b)
    (HERE/'location-review.json').write_text(json.dumps(result,sort_keys=True,
                                                       indent=2)+'\n',encoding='utf-8')
    assert result['reference_count']==12
    assert result['candidate_count']>=12


if __name__=='__main__':main()
