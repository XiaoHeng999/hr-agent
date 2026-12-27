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

const lookup = byId("lookup");
if (lookup) {
  const results = byId("results");
  let current;
  async function search(page = 1) {
    current?.abort();
    current = new AbortController();
    try {
      const fields = Object.fromEntries(new FormData(lookup));
      fields.job = Number(fields.job);
      const res = await fetch("/candidates/search", {
        method: "POST", headers: {"Content-Type":"application/json"},
        signal: current.signal, body: JSON.stringify({...fields,page})
      });
      if (!res.ok) throw new Error();
      results.innerHTML = await res.text();
    } catch (e) {
      if (e.name !== "AbortError") results.textContent = "搜索失败，请稍后重试。";
    }
  }
  lookup.onsubmit = event => { event.preventDefault(); search(); };
  lookup.onchange = event => { if (event.target.tagName === "SELECT") search(); };
  results.onclick = event => {
    if (event.target.dataset.page) {
      search(Number(event.target.dataset.page));
      lookup.scrollIntoView();
    }
  };
}

const review = byId("review");
if (review) {
  for (const button of review.querySelectorAll(".add")) {
    button.onclick = () => {
      const list = byId(button.dataset.key);
      const entry = list.firstElementChild.cloneNode(true);
      entry.querySelectorAll("input,textarea").forEach(input => { input.value = ""; });
      list.append(entry);
      entry.querySelector("input").focus();
    };
  }
  review.onsubmit = async event => {
    event.preventDefault();
    const save = review.querySelector('button:not([type])');
    save.disabled = true;
    const value = key => review.querySelector(`[name="${key}"]`).value.trim();
    const rows = id => [...byId(id).children].map(entry => {
      const fields = {};
      entry.querySelectorAll("input,textarea").forEach(input => {
        const raw = input.value.trim();
        if (["contributions", "technologies"].includes(input.name)) {
          if (raw) fields[input.name] = raw.split(input.name === "contributions" ? /\n/ : /[,，、]/).map(s=>s.trim()).filter(Boolean);
          return;
        }
        fields[input.name] = raw ? (input.type === "number" ? Number(raw) : raw) : null;
      });
      return fields;
    }).filter(row => Object.values(row).some(Boolean));
    const profile = {
      name:value("name"),email:value("email"),phone:value("phone") || null,
      education:rows("education"),experience:rows("experience"),projects:rows("projects"),
      skills:value("skills").split(/[,，、]/).map(s=>s.trim()).filter(Boolean),
      links:value("links").split("\n").map(s=>s.trim()).filter(Boolean),evidence:[]
    };
    try {
      const res = await fetch(location.pathname, {
        method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({digest:review.dataset.digest,profile})
      });
      const data = await res.json();
      if (!res.ok) throw new Error(typeof data.detail==="string" ? data.detail : "请核对字段格式，教育与工作经历分别需要院校和单位。");
      location.assign("/applications/" + data.application_id);
    } catch (e) {
      byId("error").hidden = false;
      byId("error").textContent = e.message;
      save.disabled = false;
      window.scrollTo(0,0);
    }
  };
}

const jobEditor = byId("job-editor");
if (jobEditor) jobEditor.onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(jobEditor));
  data.previous_version = Number(data.previous_version);
  const button = jobEditor.querySelector("button");
  button.dataset.url = "/jobs";
  submit(button, data);
};
