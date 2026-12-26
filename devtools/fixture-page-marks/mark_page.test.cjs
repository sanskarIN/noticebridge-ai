const {test}=require("node:test");
const assert=require("node:assert/strict");
const {createHash}=require("node:crypto");
const {markPage}=require("./mark_page.cjs");
const h=x=>createHash("sha256").update(x).digest("hex");
function make(text="\uFEFF\u{1F9EA} e\u0301 trough: \u6C34.\r\nDone",quote="\u6C34"){
 const bytes=Buffer.from(text), page={bytes,physical_page:2,printed_label:"1",text_kind:"selectable",page_identity:h("fable-page-two"),page_text_sha256:h(bytes)};
 const active={fixture:"fable",fictional_only:true,page,document_sha256:h("fable"),generation:2};
 const ref=(literal,start)=>({literal,start_byte:start,end_byte:start+Buffer.byteLength(literal),physical_page:2,page_identity:page.page_identity,page_text_sha256:page.page_text_sha256});
 const a=Buffer.byteLength(text.slice(0,text.indexOf(quote)));
 return [active,{fictional_only:true,decision:"verified-literal",answer:quote,document_sha256:active.document_sha256,generation:2,citations:[ref(quote,a)],context:ref(text,0)},text];
}
for(const [text,quote] of [[undefined,undefined],["bell: \u{1F514} set","\u{1F514}"],["label: e\u0301 end","e\u0301"],["a <b> x","<b>"],["x x x","x"]])test("projection "+String(text),()=>{
 const [a,b,s]=make(text,quote), v=markPage(a,b);
 assert.equal(v.state,"marked");assert.equal(v.physicalPage,2);assert.equal(v.pageParts.join(""),s);
 assert.equal(v.mark.start,s.indexOf(b.answer));assert.equal(v.mark.end,v.mark.start+b.answer.length);assert.equal(v.mark.text,b.answer);
});
test("second duplicate is not moved to first occurrence",()=>{
 const [a,b]=make("x x x","x");Object.assign(b.citations[0],{start_byte:2,end_byte:3});
 assert.equal(markPage(a,b).mark.start,2);
});
const controls={
 "generation replaced":(a,b)=>a.generation++, "wrong doc":a=>a.document_sha256=h("elsewhere"),
 "no page":a=>delete a.page,"blank page":a=>a.page.text_kind="blank",
 "wrong page":(a,b)=>b.citations[0].physical_page=1,"wrong page identity":(a,b)=>b.context.page_identity=h("another page"),
 "changed page":a=>a.page.bytes[0]=0x41,"nonfixture":a=>a.fictional_only=false,
 "stale mode":(a,b)=>b.decision="abstain","empty receipts":(a,b)=>b.citations=[],
 "missing context":(a,b)=>delete b.context,"split multibyte character":(a,b)=>b.citations[0].start_byte++,
 "mismatched answer":(a,b)=>b.answer="imagined", "self context":(a,b)=>b.context=b.citations[0],
 "invalid utf-8":(a,b)=>{a.page.bytes[0]=0xff; const d=h(a.page.bytes); a.page.page_text_sha256=b.context.page_text_sha256=b.citations[0].page_text_sha256=d;},
 "empty citation":(a,b)=>b.citations[0]=null
};
for(const [name,mutate] of Object.entries(controls))test(name,()=>{
 const [a,b]=make();mutate(a,b);const result=markPage(a,b);assert.equal(result.state,"withheld");assert.equal(result.mark,null);
});