const byId = id => document.getElementById(id);
async function submit(control, data, method="POST") {
  control.disabled = true;
  try {
    const response = await fetch(control.dataset.url, {
      method, headers: {"Content-Type":"application/json"}, body:JSON.stringify(data)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : result.error || "操作失败，请核对内容并刷新");
    location.reload();
  } catch (error) {
    byId("error").hidden = false;
    byId("error").textContent = error.message;
    window.scrollTo(0,0);
    if(control.id !== "approve") control.disabled = false;
  }
}
document.querySelectorAll("button[data-url]:not(#actions button)").forEach(button => {
  button.onclick = () => {
    const job = button.parentElement.querySelector("select");
    submit(button, job ? {job_id:Number(job.value)} : {});
  };
});
const stage = byId("stage");
if(stage) stage.onchange = () => {
  if(stage.value==="closed" && !confirm("关闭申请并取消待批邮件？")) return location.reload();
  submit(stage,{stage:stage.value},"PATCH");
};
if(byId("actions")) {
  const {version,hash,mode} = byId("actions").dataset;
  const subject=byId("subject"), body=byId("body"), save=byId("save"), approve=byId("approve");
  const dirty = () => subject.value!==subject.defaultValue || body.value!==body.defaultValue;
  subject.oninput=body.oninput=()=>{save.disabled=!dirty(); approve.disabled=dirty();};
  save.onclick=()=>submit(save,{version:Number(version),subject:subject.value,body:body.value});
  approve.onclick=()=>{
    if(!dirty() && confirm("确认"+approve.textContent+"当前版本 v"+version+"？"))
      submit(approve,{version:Number(version),content_hash:hash,mode});
  };
}

const verify=byId("verify");
if(verify) byId("resolve").onclick=()=>{
  const button=byId("resolve");
  const result=byId("outcome").value;
  const receipt=byId("receipt").value.trim();
  if(result!=="not_sent" && !receipt) return alert("请填写回执");
  if(!confirm("已人工核对发件箱？确认未发出时，开放申请会生成新的待批版本。")) return;
  button.dataset.url="/drafts/"+verify.dataset.id+"/reconcile";
  submit(button,{version:Number(verify.dataset.version),result,receipt});
};
