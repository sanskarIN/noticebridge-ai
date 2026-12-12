"""Deterministic fictional cross-language transcript citation fixture."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from noticebridge.chat_transcript_replay import check_chat_transcript

HERE=Path(__file__).resolve().parent


def create():
    original='Private fictional event deadline is 27 February 2027'
    updated='Private fictional event deadline is 04 March 2027'
    def doc(role):
        return SimpleNamespace(id=role,filename=f'{role}.pdf',page_count=1,
            sha256=hashlib.sha256(f'{role} fixture PDF bytes'.encode()).hexdigest())
    docs=[doc('original'),doc('revised')]
    def source(role,quote):
        return SimpleNamespace(document_id=role,filename=f'{role}.pdf',page=1,
            text=quote,bbox=(48.0,75.0,446.0,95.0),extraction_method='native',
            page_width=595.0,page_height=842.0,page_rotation=0)
    a=source('original',original)
    b=source('revised',updated)
    report=SimpleNamespace(documents=docs,findings=[SimpleNamespace(
        id='f1',original=a,revised=b,supporting_evidence=[])])
    def citation(item):
        return {'finding_id':'f1','document_id':item.document_id,'filename':item.filename,
            'page':item.page,'text':item.text,'extraction_method':item.extraction_method,
            'bbox':list(item.bbox),'page_width':item.page_width,
            'page_height':item.page_height,'page_rotation':item.page_rotation}
    transcript={'schema_version':1,'source':'noticebridge-report-only-local-chat',
        'report_fingerprint':'|'.join(f'{doc.id}:{doc.sha256}' for doc in docs),
        'documents':[{'role':doc.id,'sha256':doc.sha256,'filename':doc.filename}
                     for doc in docs],
        'limitations':[
            'Extractive questions over comparison findings only; not a full PDF QA transcript.',
            'No official authority or issuer authentication was independently established.',
            'Do not treat unverified text, OCR or semantic suggestions as instructions.',
        ],
        'exchanges':[{'question':'Which deadline changed?',
            'answer':{'kind':'findings','certainty':'report_finding',
             'heading':'Text difference in fictional notices',
             'paragraphs':['Inspect the original and revised documents.'],
             'bullets':[],'finding_ids':['f1'],
             'limitation':'Issuer and newer amendments are not verified.',
             'citations':[citation(a),citation(b)]}},
            {'question':'Is the issuer official?',
             'answer':{'kind':'authority','certainty':'limited',
              'heading':'Issuer identity not independently authenticated',
              'paragraphs':['Check the issuing organization itself.'],
              'bullets':[],'finding_ids':[],
              'limitation':'No source signature has been validated.',
              'citations':[]}}],
    }
    output={
        'documents':[vars(item) for item in docs],
        'findings':[{'id':'f1','original':vars(a),'revised':vars(b),
                     'supporting_evidence':[]}],
    }
    raw=(json.dumps(transcript,indent=2,ensure_ascii=False)+'\n').encode()
    result=check_chat_transcript(raw,report)
    (HERE/'report.json').write_text(json.dumps(output,indent=2)+'\n')
    (HERE/'transcript.json').write_bytes(raw)
    (HERE/'audit.json').write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':create()
