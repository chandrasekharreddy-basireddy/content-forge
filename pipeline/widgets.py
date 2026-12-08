"""Interactive views for the generated outputs.

Each function returns one self-contained HTML block: no external CSS, no
external JavaScript, no network. Streamlit renders it in an iframe, so the
markup has to bring everything with it. All model text is escaped before it
goes in.

The plain list view in app.py stays as a fallback, so a blocked iframe never
loses the content.
"""

import html
import json


def _data(value) -> str:
    """JSON for a script tag, with the sequence that would close it removed."""
    return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")


BASE_CSS = """
:root{--bg:#ffffff;--fg:#1b1b1f;--muted:#5f6470;--line:#e3e6ec;--accent:#1f3864;
--good:#1f7a4d;--goodbg:#e7f6ee;--bad:#a8323a;--badbg:#fdeceb;--card:#f7f9fc}
@media (prefers-color-scheme: dark){
:root{--bg:#111318;--fg:#e8eaf0;--muted:#9aa1b0;--line:#2a2f3a;--accent:#9db4e0;
--good:#7ddba8;--goodbg:#12301f;--bad:#f2a1a6;--badbg:#3a1a1c;--card:#181c23}}
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:transparent;color:var(--fg);
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
.wrap{padding:4px 2px}
.muted{color:var(--muted);font-size:12px}
.row{display:flex;align-items:center;justify-content:space-between;gap:8px}
button{font:inherit;color:var(--fg);background:var(--card);border:1px solid var(--line);
border-radius:8px;padding:7px 14px;cursor:pointer}
button:hover:not(:disabled){border-color:var(--accent)}
button:disabled{opacity:.45;cursor:default}
.primary{background:var(--accent);color:#fff;border-color:var(--accent)}
"""


def flashcards_html(cards: list[dict]) -> str:
    """A deck you click to flip, with keyboard control."""
    cards = [{"front": str(c.get("front", "")), "back": str(c.get("back", ""))} for c in cards]
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><style>{BASE_CSS}
#deck{{perspective:1200px;margin:10px 0}}
#card{{position:relative;width:100%;height:230px;transform-style:preserve-3d;
transition:transform .45s;cursor:pointer}}
#card.flipped{{transform:rotateY(180deg)}}
.face{{position:absolute;inset:0;backface-visibility:hidden;border:1px solid var(--line);
border-radius:14px;padding:20px;display:flex;align-items:center;justify-content:center;
text-align:center;background:var(--card);font-size:17px;line-height:1.45;overflow:auto}}
.back{{transform:rotateY(180deg);background:var(--bg);font-size:16px}}
.tag{{position:absolute;top:10px;left:14px;font-size:11px;letter-spacing:.08em;
text-transform:uppercase;color:var(--muted)}}
</style></head><body><div class="wrap">
<div class="row"><span class="muted" id="count"></span><span class="muted">click the card or press space</span></div>
<div id="deck"><div id="card" tabindex="0" role="button" aria-label="Flashcard, press to flip">
  <div class="face"><span class="tag">question</span><div id="front"></div></div>
  <div class="face back"><span class="tag">answer</span><div id="back"></div></div>
</div></div>
<div class="row"><button id="prev">Previous</button>
<span class="muted" id="pos"></span>
<button id="next" class="primary">Next</button></div>
</div><script>
const cards = {_data(cards)};
let i = 0, flipped = false;
const card = document.getElementById('card');
function draw(){{
  document.getElementById('front').textContent = cards[i].front;
  document.getElementById('back').textContent = cards[i].back;
  document.getElementById('count').textContent = 'Flashcard ' + (i+1) + ' of ' + cards.length;
  document.getElementById('pos').textContent = (i+1) + ' / ' + cards.length;
  card.classList.remove('flipped'); flipped = false;
  document.getElementById('prev').disabled = i === 0;
  document.getElementById('next').textContent = i === cards.length-1 ? 'Restart' : 'Next';
}}
function flip(){{ flipped = !flipped; card.classList.toggle('flipped', flipped); }}
function move(step){{
  if (step > 0 && i === cards.length-1) {{ i = 0; }} else {{ i = Math.min(cards.length-1, Math.max(0, i+step)); }}
  draw();
}}
card.addEventListener('click', flip);
document.getElementById('prev').addEventListener('click', () => move(-1));
document.getElementById('next').addEventListener('click', () => move(1));
document.addEventListener('keydown', e => {{
  if (e.key === ' ' || e.key === 'Enter') {{ e.preventDefault(); flip(); }}
  if (e.key === 'ArrowRight') move(1);
  if (e.key === 'ArrowLeft') move(-1);
}});
draw();
</script></body></html>"""


def quiz_html(questions: list[dict]) -> str:
    """One question at a time, marked as soon as an option is picked."""
    clean = []
    for q in questions:
        options = [str(o) for o in q.get("options", [])][:4]
        index = q.get("answer_index")
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(options):
            index = 0
        clean.append(
            {
                "question": str(q.get("question", "")),
                "options": options,
                "answer": index,
                "explanation": str(q.get("explanation", "")),
            }
        )
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><style>{BASE_CSS}
#q{{font-size:17px;font-weight:600;line-height:1.4;margin:8px 0 14px}}
.opt{{display:block;width:100%;text-align:left;margin:7px 0;padding:11px 14px;border-radius:10px}}
.opt.correct{{background:var(--goodbg);border-color:var(--good);color:var(--good);font-weight:600}}
.opt.wrong{{background:var(--badbg);border-color:var(--bad);color:var(--bad)}}
#why{{margin:12px 0;padding:11px 13px;border-left:3px solid var(--accent);
background:var(--card);border-radius:0 8px 8px 0;font-size:14px;line-height:1.5;display:none}}
#score{{font-size:20px;font-weight:700;margin:10px 0}}
.bar{{height:4px;background:var(--line);border-radius:2px;overflow:hidden;margin:6px 0 2px}}
.bar > i{{display:block;height:100%;background:var(--accent);width:0}}
</style></head><body><div class="wrap">
<div class="row"><span class="muted" id="pos"></span><span class="muted" id="tally"></span></div>
<div class="bar"><i id="fill"></i></div>
<div id="q"></div><div id="opts"></div><div id="why"></div>
<div class="row"><button id="restart">Start again</button><button id="next" class="primary" disabled>Next</button></div>
</div><script>
const qs = {_data(clean)};
let i = 0, right = 0, answered = false;
const opts = document.getElementById('opts');
function draw(){{
  answered = false;
  const q = qs[i];
  document.getElementById('q').textContent = q.question;
  document.getElementById('pos').textContent = 'Question ' + (i+1) + ' of ' + qs.length;
  document.getElementById('tally').textContent = right + ' correct';
  document.getElementById('fill').style.width = (100*(i)/qs.length) + '%';
  document.getElementById('why').style.display = 'none';
  document.getElementById('next').disabled = true;
  document.getElementById('next').textContent = i === qs.length-1 ? 'See score' : 'Next';
  opts.innerHTML = '';
  q.options.forEach((text, index) => {{
    const b = document.createElement('button');
    b.className = 'opt'; b.textContent = String.fromCharCode(65+index) + '. ' + text;
    b.addEventListener('click', () => pick(index, b));
    opts.appendChild(b);
  }});
}}
function pick(index, button){{
  if (answered) return;
  answered = true;
  const q = qs[i];
  const buttons = [...opts.children];
  buttons.forEach((b, k) => {{
    b.disabled = true;
    if (k === q.answer) b.classList.add('correct');
    if (k === index && k !== q.answer) b.classList.add('wrong');
  }});
  if (index === q.answer) right += 1;
  const why = document.getElementById('why');
  why.style.display = 'block';
  why.textContent = (index === q.answer ? 'Correct. ' : 'Not quite. ') + q.explanation;
  document.getElementById('tally').textContent = right + ' correct';
  document.getElementById('next').disabled = false;
  document.getElementById('fill').style.width = (100*(i+1)/qs.length) + '%';
}}
function next(){{
  if (i < qs.length-1) {{ i += 1; draw(); return; }}
  document.getElementById('q').textContent = 'You scored ' + right + ' out of ' + qs.length;
  document.getElementById('pos').textContent = 'Finished';
  document.getElementById('why').style.display = 'none';
  opts.innerHTML = '';
  document.getElementById('next').disabled = true;
  document.getElementById('fill').style.width = '100%';
}}
document.getElementById('next').addEventListener('click', next);
document.getElementById('restart').addEventListener('click', () => {{ i = 0; right = 0; draw(); }});
document.addEventListener('keydown', e => {{
  if (e.key === 'ArrowRight' && !document.getElementById('next').disabled) next();
  const n = Number(e.key);
  if (n >= 1 && n <= 4) {{ const b = opts.children[n-1]; if (b && !b.disabled) b.click(); }}
}});
draw();
</script></body></html>"""


def slides_html(slides: list[dict], source: str = "") -> str:
    """A deck: one 16:9 slide at a time, arrow keys, notes on demand."""
    clean = [
        {
            "title": str(s.get("title", "")),
            "bullets": [str(b) for b in s.get("bullets", [])],
            "notes": str(s.get("notes", "")),
        }
        for s in slides
    ]
    return f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><style>{BASE_CSS}
#slide{{position:relative;width:100%;aspect-ratio:16/9;min-height:220px;border:1px solid var(--line);
border-radius:12px;background:var(--card);padding:26px 28px;overflow:auto;display:flex;
flex-direction:column;justify-content:center}}
#title{{font-size:22px;font-weight:700;line-height:1.25;margin:0 0 14px;color:var(--accent)}}
#slide.first #title{{font-size:26px;text-align:center}}
#bullets{{margin:0;padding-left:20px}}
#bullets li{{margin:7px 0;font-size:15px;line-height:1.45}}
#notes{{margin-top:14px;padding:10px 12px;border-radius:8px;background:var(--bg);
border:1px dashed var(--line);font-size:13px;line-height:1.5;color:var(--muted);display:none}}
.nav{{display:flex;align-items:center;justify-content:space-between;margin-top:10px;gap:8px}}
.dots{{display:flex;gap:5px}}
.dots i{{width:7px;height:7px;border-radius:50%;background:var(--line);display:block}}
.dots i.on{{background:var(--accent)}}
</style></head><body><div class="wrap">
<div id="slide"><div id="title"></div><ul id="bullets"></ul><div id="notes"></div></div>
<div class="nav"><button id="prev">Previous</button>
<div class="dots" id="dots"></div>
<button id="notesbtn">Notes</button><button id="next" class="primary">Next</button></div>
<div class="muted" id="pos" style="margin-top:6px"></div>
</div><script>
const slides = {_data(clean)};
let i = 0, showNotes = false;
const slide = document.getElementById('slide');
function draw(){{
  const s = slides[i];
  slide.classList.toggle('first', i === 0);
  document.getElementById('title').textContent = s.title;
  const list = document.getElementById('bullets');
  list.innerHTML = '';
  s.bullets.forEach(b => {{ const li = document.createElement('li'); li.textContent = b; list.appendChild(li); }});
  const notes = document.getElementById('notes');
  notes.textContent = s.notes;
  notes.style.display = showNotes && s.notes ? 'block' : 'none';
  document.getElementById('pos').textContent = 'Slide ' + (i+1) + ' of ' + slides.length;
  document.getElementById('prev').disabled = i === 0;
  document.getElementById('next').disabled = i === slides.length-1;
  const dots = document.getElementById('dots');
  dots.innerHTML = '';
  slides.forEach((_, k) => {{ const d = document.createElement('i'); if (k === i) d.className = 'on'; dots.appendChild(d); }});
}}
function move(step){{ i = Math.min(slides.length-1, Math.max(0, i+step)); draw(); }}
document.getElementById('prev').addEventListener('click', () => move(-1));
document.getElementById('next').addEventListener('click', () => move(1));
document.getElementById('notesbtn').addEventListener('click', () => {{
  showNotes = !showNotes; draw();
}});
document.addEventListener('keydown', e => {{
  if (e.key === 'ArrowRight' || e.key === 'PageDown') move(1);
  if (e.key === 'ArrowLeft' || e.key === 'PageUp') move(-1);
}});
draw();
</script></body></html>"""


def text_of(obj: dict) -> str:
    """A plain-text rendering, for the fallback view and for copying."""
    return html.escape(json.dumps(obj, ensure_ascii=False, indent=2))
