#!/usr/bin/env python3
"""Local-only browser UI for annotating CV evidence tasks.

Run this against a generated cv_evidence_annotation_tasks.jsonl file.
Only the train split is exposed. Source tasks are never modified.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

LABELS = {
    "mentioned_only": "Mentioned only — the skill appears, but use is not demonstrated.",
    "demonstrated_in_project": "Demonstrated in a project.",
    "demonstrated_in_work": "Demonstrated through employment or work.",
    "demonstrated_elsewhere": "Demonstrated in another context.",
    "not_relevant_or_false_positive": "Not relevant or false positive — the passage does not support this skill.",
}

HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LI-Match CV Evidence Annotator</title>
<style>
:root{font-family:system-ui,-apple-system,Segoe UI,sans-serif;color:#172033;background:#f4f6fa}
body{margin:0}.wrap{max-width:920px;margin:28px auto;padding:0 18px}
header,.panel{background:white;border:1px solid #dce2ec;border-radius:14px;padding:20px;margin-bottom:16px}
h1{font-size:1.45rem;margin:0 0 6px}h2{font-size:1.05rem;margin:0 0 12px}
.muted{color:#596579;font-size:.92rem}.bar{height:9px;background:#e8edf5;border-radius:20px;overflow:hidden;margin:12px 0}
#progress{height:100%;width:0;background:#2563eb;transition:width .2s}
.row{display:flex;gap:12px;align-items:center;flex-wrap:wrap}
.spread{justify-content:space-between}.pill{background:#edf2ff;color:#2448a4;border-radius:20px;padding:4px 10px;font-size:.82rem}
#passage{white-space:pre-wrap;line-height:1.65;font-size:1.08rem;background:#f8fafc;border:1px solid #e2e8f0;padding:18px;border-radius:10px}
label{display:block;margin:12px 0 6px;font-weight:600}
select,textarea,button{font:inherit;border-radius:9px;padding:10px;border:1px solid #cbd5e1}
select,textarea{width:100%;box-sizing:border-box;background:white}
textarea{min-height:78px;resize:vertical}
button{cursor:pointer;background:white}button.primary{background:#1d4ed8;color:white;border-color:#1d4ed8}
button:disabled{opacity:.45;cursor:not-allowed}
#status{min-height:24px;margin-top:10px;font-size:.9rem}
.small{font-size:.82rem;color:#64748b}
@media(max-width:600px){.wrap{margin:12px auto}.panel,header{padding:15px}}
</style>
</head>
<body><main class="wrap">
<header>
 <div class="row spread"><div><h1>CV evidence annotation</h1><div class="muted">Single-user local review · Training split only</div></div><span class="pill" id="split">TRAIN</span></div>
 <div class="bar"><div id="progress"></div></div>
 <div class="row spread"><span id="counts" class="muted">Loading tasks…</span><span id="position" class="muted"></span></div>
</header>
<section class="panel">
 <div class="row spread"><h2 id="skill">Loading…</h2><span class="pill" id="source"></span></div>
 <div class="muted" id="taskid"></div>
 <label>CV passage</label><div id="passage">Loading annotation tasks…</div>
 <label for="label">Evidence label</label>
 <select id="label">
  <option value="">Choose a label…</option>
  <option value="mentioned_only">Mentioned only — skill appears, use is not demonstrated</option>
  <option value="demonstrated_in_project">Demonstrated in a project</option>
  <option value="demonstrated_in_work">Demonstrated through work</option>
  <option value="demonstrated_elsewhere">Demonstrated in another context</option>
  <option value="not_relevant_or_false_positive">Not relevant / false positive</option>
 </select>
 <label for="note">Reviewer note (optional)</label>
 <textarea id="note" maxlength="1000" placeholder="Explain an ambiguous decision. Do not enter names or contact details."></textarea>
 <div class="small">Save each decision before moving on. Existing saved annotations can be changed.</div>
 <div class="row spread" style="margin-top:16px">
  <button id="prev">← Previous</button>
  <div class="row"><button id="next">Next →</button><button class="primary" id="save">Save annotation</button></div>
 </div>
 <div id="status" role="status"></div>
</section>
</main>
<script>
let tasks=[], annotations={}, index=0;
const $=id=>document.getElementById(id);
function render(){
 if(!tasks.length){$('skill').textContent='No training tasks found';$('passage').textContent='Check that the input JSONL contains tasks with split="train".';return}
 const t=tasks[index], a=annotations[t.task_id]||{};
 $('skill').textContent=t.skill_name||('Skill ID '+t.skill_id);
 $('source').textContent=t.candidate_source||'candidate';
 $('taskid').textContent='Task '+t.task_id;
 $('passage').textContent=t.passage;
 $('label').value=a.label||'';
 $('note').value=a.note||'';
 $('position').textContent=(index+1)+' / '+tasks.length;
 const done=Object.keys(annotations).length;
 $('counts').textContent=done+' of '+tasks.length+' annotated · '+(tasks.length-done)+' remaining';
 $('progress').style.width=(done/tasks.length*100)+'%';
 $('prev').disabled=index===0;$('next').disabled=index===tasks.length-1;
 $('status').textContent=a.label?'Previously saved · you can revise this annotation':'Not yet annotated';
}
async function load(){
 const r=await fetch('/api/state');if(!r.ok)throw new Error(await r.text());
 const d=await r.json();tasks=d.tasks;annotations=d.annotations;render();
}
async function save(){
 const t=tasks[index], label=$('label').value, note=$('note').value;
 if(!label){$('status').textContent='Choose one of the five labels before saving.';return false}
 $('save').disabled=true;
 try{
  const r=await fetch('/api/annotation',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task_id:t.task_id,label,note})});
  const d=await r.json();if(!r.ok)throw new Error(d.error||'Save failed');
  annotations[t.task_id]=d.annotation;render();$('status').textContent='Saved locally at '+d.annotation.reviewed_at_utc;
  return true;
 }catch(e){$('status').textContent='Could not save: '+e.message;return false}
 finally{$('save').disabled=false}
}
$('save').addEventListener('click',save);
$('prev').addEventListener('click',()=>{index=Math.max(0,index-1);render()});
$('next').addEventListener('click',()=>{index=Math.min(tasks.length-1,index+1);render()});
load().catch(e=>$('status').textContent='Could not load tasks: '+e.message);
</script>
</body></html>"""


def load_tasks(path: Path) -> list[dict]:
    tasks = []
    seen = set()
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if row.get("split") != "train":
                continue
            task_id = row.get("task_id")
            if not task_id or task_id in seen:
                raise ValueError(f"Missing or duplicate task_id at line {line_no}")
            if not row.get("passage") or not row.get("skill_name"):
                raise ValueError(f"Missing passage or skill_name at line {line_no}")
            if row.get("gold_label") is not None:
                raise ValueError(f"Expected unlabelled task at line {line_no}")
            seen.add(task_id)
            tasks.append(row)
    return tasks


def load_annotations(path: Path, task_ids: set[str]) -> dict[str, dict]:
    result = {}
    if not path.exists():
        return result
    with path.open(encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            task_id = row.get("task_id")
            if task_id not in task_ids or row.get("label") not in LABELS:
                raise ValueError(f"Invalid annotation at line {line_no}; task or label not recognised")
            result[task_id] = row
    return result


def save_annotations(path: Path, annotations: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    with temp.open("w", encoding="utf-8", newline="\n") as handle:
        for task_id in sorted(annotations):
            handle.write(json.dumps(annotations[task_id], ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def make_handler(tasks: list[dict], output: Path):
    task_by_id = {row["task_id"]: row for row in tasks}
    annotations = load_annotations(output, set(task_by_id))
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def _json(self, status: int, payload: dict):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            route = urlparse(self.path).path
            if route == "/":
                data = HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            elif route == "/api/state":
                with lock:
                    snapshot = dict(annotations)
                self._json(200, {"tasks": tasks, "annotations": snapshot})
            else:
                self._json(404, {"error": "Not found"})

        def do_POST(self):
            if urlparse(self.path).path != "/api/annotation":
                self._json(404, {"error": "Not found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 10000:
                    raise ValueError("Invalid request size")
                payload = json.loads(self.rfile.read(length))
                task_id = str(payload.get("task_id", ""))
                label = payload.get("label")
                note = str(payload.get("note", "")).strip()
                if task_id not in task_by_id:
                    raise ValueError("Task is not in the training split")
                if label not in LABELS:
                    raise ValueError("Choose one of the five allowed labels")
                if len(note) > 1000:
                    raise ValueError("Reviewer note is too long")
                annotation = {
                    "task_id": task_id,
                    "label": label,
                    "note": note,
                    "reviewed_at_utc": datetime.now(timezone.utc).isoformat(),
                }
                with lock:
                    annotations[task_id] = annotation
                    save_annotations(output, annotations)
                self._json(200, {"annotation": annotation})
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                self._json(400, {"error": str(exc)})

        def log_message(self, fmt, *args):
            # Avoid logging request bodies or CV passage content.
            return

    return Handler


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tasks", type=Path, help="path to cv_evidence_annotation_tasks.jsonl")
    parser.add_argument("--output", type=Path, help="annotation JSONL output path")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    source = args.tasks.resolve()
    output = (args.output or source.with_name("cv_evidence_annotations.jsonl")).resolve()
    if source == output:
        parser.error("Output must be separate from the source task file")
    tasks = load_tasks(source)
    if not tasks:
        parser.error("No training-split tasks found in the input file")
    try:
        load_annotations(output, {row["task_id"] for row in tasks})
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(f"Could not load existing annotations: {exc}")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(tasks, output))
    print(f"Loaded {len(tasks)} training tasks.")
    print(f"Annotations will be saved to: {output}")
    print(f"Open http://127.0.0.1:{args.port} in your browser.")
    print("Local-only server; press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nAnnotation server stopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
