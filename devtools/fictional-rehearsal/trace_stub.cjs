"use strict";
const origin="http://127.0.0.1:4188";
const steps=["empty-submit-blocked","attach-first","first-quote","open-physical-page-one","close-source","replace-same-display-name","old-source-cleared","unsupported-without-citation"];
function review(events){
 if(!Array.isArray(events)||events.length>128)return {state:"withheld",reason:"shape-or-limit"};
 let next=0, local=0,external=0,compare=0,other=0;
 function no(reason){return {state:"withheld",reason};}
 for(const e of events){
  if(!e || typeof e!=="object" || Array.isArray(e))return no("bad-event");
  const keys=Object.keys(e).sort().join(",");
  if(e.kind==="request"){
   if(keys!=="kind,method,url"||typeof e.url!=="string"||e.url.length>2048||!["GET","HEAD","POST","PUT","PATCH","DELETE","OPTIONS"].includes(e.method))return no("bad-request");
   let u;try{u=new URL(e.url)}catch{return no("unparseable-request");}
   if(u.username||u.password||!["http:","https:"].includes(u.protocol))return no("unqualified-url");
   if(u.origin!==origin)external++;
   else if(/^\/api\/compare(?:\/|$)/i.test(u.pathname)||u.pathname.includes("%"))compare++;
   else if(["GET","HEAD"].includes(e.method))local++;
   else other++;
  }else if(e.kind==="operator-step"){
   if(keys!=="kind,outcome,step"||e.step!==steps[next]||e.outcome!=="observed")return no("operator-order-or-outcome");
   next++;
  }else return no("unknown-event");
 }
 if(next!==steps.length)return no("missing-observation");
 if(!local)return no("no-local-request-observed");
 const network={localGetHead:local,external,compareOrEncodedPath:compare,otherSameOrigin:other};
 return {state:external||compare||other?"withheld":"synthetic-receipt-shape",
         ...(external||compare||other?{reason:"network-outside-loopback-reads"}:{}),
         stepsDeclared:next,network,liveProof:false};
}
module.exports={review,steps:Object.freeze(steps)};