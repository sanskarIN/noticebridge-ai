"use strict";
const {createHash}=require("node:crypto");
const {TextDecoder}=require("node:util");
const refuse=reason=>({state:"withheld",reason,mark:null});
const decode=bytes=>new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(bytes);
const sha=bytes=>createHash("sha256").update(bytes).digest("hex");
const isSha=x=>typeof x==="string" && /^[a-f0-9]{64}$/.test(x);
function projection(bytes,ref){
  const {start_byte:l,end_byte:r,literal}=ref;
  if(!Number.isSafeInteger(l)||!Number.isSafeInteger(r)||l<0||l>=r||r>bytes.length||
     typeof literal!=="string"||!literal.trim()) throw new Error("range");
  const a=decode(bytes.subarray(0,l)), b=decode(bytes.subarray(l,r));
  decode(bytes.subarray(r));
  if(b!==literal)throw new Error("literal");
  return [a.length,a.length+b.length];
}
function markPage(active, proof) {
  if(proof?.decision==="abstain")return refuse("no-supported-proof");
  if(!active||!proof||active.fictional_only!==true||proof.fictional_only!==true||
     proof.decision!=="verified-literal"||!isSha(active.document_sha256)||
     active.document_sha256!==proof.document_sha256||!Number.isSafeInteger(active.generation)||
     active.generation<1||active.generation!==proof.generation)return refuse("no-current-fixture-proof");
  if(!Array.isArray(proof.citations)||proof.citations.length!==1||!proof.context)return refuse("no-single-page-proof");
  const x=proof.citations[0], cx=proof.context, p=active.page;
  if(!p||!x||!Number.isSafeInteger(p.physical_page)||p.physical_page<1||
     !isSha(p.page_identity)||!isSha(p.page_text_sha256)||p.text_kind!=="selectable"||
     !Buffer.isBuffer(p.bytes)||p.bytes.length>32768||
     [x,cx].some(r=>r.physical_page!==p.physical_page||r.page_identity!==p.page_identity||
      r.page_text_sha256!==p.page_text_sha256)||sha(p.bytes)!==p.page_text_sha256||
      x.literal!==proof.answer)return refuse("missing-or-changed-page");
  try{
    const [l,r]=projection(p.bytes,x), [cl,cr]=projection(p.bytes,cx);
    if(cl>l||r>cr||(cl===l&&cr===r))return refuse("quote-not-inside-context");
    const text=decode(p.bytes);
    return {state:"marked",unit:"UTF-16-code-unit",physicalPage:p.physical_page,
      mark:{start:l,end:r,text:text.slice(l,r)},
      context:{start:cl,end:cr,text:text.slice(cl,cr)},
      pageParts:[text.slice(0,l),text.slice(l,r),text.slice(r)]};
  }catch{return refuse("invalid-page-offset");}
}
module.exports={markPage};