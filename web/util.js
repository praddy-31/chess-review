"use strict";

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : s;
const normSearch = s => (s || "").toLowerCase().normalize("NFKD").replace(/[̀-ͯ]/g, "").replace(/['’‘`´]/g, "")
  .replace(/[-_:,./()]+/g, " ").replace(/\s+/g, " ").trim();

const fmtTC = tc => {
  const m = /^(\d+)(?:\+(\d+))?$/.exec(tc || "");
  if (!m) return tc || "—";
  const base = +m[1], inc = +(m[2] || 0);
  const b = base >= 60 ? (base % 60 ? (base / 60).toFixed(1) : base / 60) : base + "s";
  return `${b}+${inc}`;
};
const fmtClock = s => s == null ? "" : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const fmtS = s => s >= 60 ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : `${Math.round(s)} s`;
const plFmt = s => {
  s = Math.max(0, s);
  const m = Math.floor(s / 60), r = s - 60 * m;
  return s < 10 ? `${m}:${r.toFixed(1).padStart(4, "0")}` : `${m}:${String(Math.floor(r)).padStart(2, "0")}`;
};
const ago = t => {
  const s = (Date.now() / 1000) - t;
  if (s < 90) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(t * 1000).toLocaleDateString();
};
const whenTxt = t => {
  const m = Math.round((t * 1000 - Date.now()) / 60000);
  return m <= 0 ? "now" : m < 60 ? `in ${m} min` : `at ${new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
};

const pct = v => v == null ? "—" : `${v}%`;
const jobPct = j => j.total ? Math.round(100 * j.done / j.total) : 0;
const signed = v => v == null ? "" : `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v)}`;
const evalTxt = v => v == null ? "" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}`;
const evalWhite = l => l.mate != null ? (l.mate > 0 ? 99 : -99) : (l.cp || 0) / 100;
const evalStr = l => l.mate != null ? (l.mate > 0 ? `#${l.mate}` : `#-${-l.mate}`)
  : `${l.cp > 0 ? "+" : l.cp < 0 ? "−" : ""}${Math.abs((l.cp || 0) / 100).toFixed(2)}`;
function winPct(pawns) {
  const p = Math.abs(pawns) === 99 ? pawns : Math.max(-10, Math.min(10, pawns));
  return 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * p * 100)) - 1);
}

const turnOf = fen => fen.split(" ")[1] === "w" ? "White" : "Black";
const moveNo = fen => +fen.split(" ")[5] || 1;
const labelFrom = fen => `${moveNo(fen)}${turnOf(fen) === "White" ? "." : "..."}`;
const sanLine = (sans, from = 0) => sans.map((s, i) => ((i + from) % 2 === 0 ? `${(i + from) / 2 + 1}.`
  : i === 0 ? `${Math.floor((i + from) / 2) + 1}...` : "") + s).join(" ");
const opName = n => n ? n.replace(/^[A-E]\d\d\s/, "") : "";

if (typeof module === "object") module.exports = { esc, cap, normSearch, fmtTC, fmtClock, fmtS, plFmt, ago, whenTxt, pct, jobPct, signed,
  evalTxt, evalWhite, evalStr, winPct, turnOf, moveNo, labelFrom, sanLine, opName };
