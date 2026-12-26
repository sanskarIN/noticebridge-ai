const {test}=require("node:test"), a=require("node:assert/strict");
const {review,steps}=require("./trace_stub.cjs");
const good=()=>[{kind:"request",method:"GET",url:"http://127.0.0.1:4188/?fake-secret=never-retain"},...steps.map(step=>({kind:"operator-step",step,outcome:"observed"}))];
test("good declared synthetic sequence retains no URLs",()=>{const x=review(good());a.equal(x.state,"synthetic-receipt-shape");a.equal(x.liveProof,false);a.ok(!JSON.stringify(x).includes("fake-secret"));});
for(const [name,edit] of Object.entries({external:x=>x[0].url="https://example.invalid/private?q=fictional",compare:x=>x[0].url="http://127.0.0.1:4188/api/compare",encoded:x=>x[0].url="http://127.0.0.1:4188/%61pi/compare",post:x=>x[0].method="POST",rawpath:x=>x[3].filename="fictional.pdf",outoforder:x=>[x[2],x[3]]=[x[3],x[2]],missing:x=>x.pop(),nofetch:x=>x.shift(),oversize:x=>x.push(...Array(129).fill(x[0]))})){
 test(name+" withheld",()=>{const x=good();edit(x);const r=review(x);a.equal(r.state,"withheld");a.ok(!JSON.stringify(r).includes("fictional.pdf"));});
}