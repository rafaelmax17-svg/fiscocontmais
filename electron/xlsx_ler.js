'use strict';
// Leitor simples de .xlsx (só leitura, primeira planilha) sem dependências: o .xlsx é um zip de XMLs.
// Devolve as linhas como listas de textos, na ordem das colunas (A, B, C…).

const fs = require('fs');
const zlib = require('zlib');

function _zip(buf) {
  // fim do diretório central (procura de trás para frente)
  let eocd = -1;
  for (let i = buf.length - 22; i >= Math.max(0, buf.length - 65557); i--) if (buf.readUInt32LE(i) === 0x06054b50) { eocd = i; break; }
  if (eocd < 0) throw new Error('o arquivo não é uma planilha .xlsx válida');
  const n = buf.readUInt16LE(eocd + 10);
  let p = buf.readUInt32LE(eocd + 16);
  const arqs = {};
  for (let k = 0; k < n; k++) {
    if (buf.readUInt32LE(p) !== 0x02014b50) break;
    const metodo = buf.readUInt16LE(p + 10), tam = buf.readUInt32LE(p + 20);
    const ln = buf.readUInt16LE(p + 28), lx = buf.readUInt16LE(p + 30), lc = buf.readUInt16LE(p + 32);
    const local = buf.readUInt32LE(p + 42);
    const nome = buf.slice(p + 46, p + 46 + ln).toString('utf8');
    arqs[nome] = () => {
      const ini = local + 30 + buf.readUInt16LE(local + 26) + buf.readUInt16LE(local + 28);
      const dado = buf.slice(ini, ini + tam);
      return (metodo === 8 ? zlib.inflateRawSync(dado) : dado).toString('utf8');
    };
    p += 46 + ln + lx + lc;
  }
  return arqs;
}

const _ent = (s) => String(s).replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&apos;/g, "'")
  .replace(/&#(\d+);/g, (_m, d) => String.fromCharCode(+d)).replace(/&#x([0-9a-f]+);/gi, (_m, h) => String.fromCharCode(parseInt(h, 16))).replace(/&amp;/g, '&');
const _textos = (xml) => [...String(xml).matchAll(/<t(?:\s[^>]*)?>([\s\S]*?)<\/t>/g)].map((m) => _ent(m[1])).join('');
const _col = (ref) => { let n = 0; for (const ch of String(ref).replace(/\d+/g, '')) n = n * 26 + (ch.charCodeAt(0) - 64); return n - 1; };

function lerXlsx(caminho) {
  const z = _zip(fs.readFileSync(caminho));
  const compart = z['xl/sharedStrings.xml'] ? [...z['xl/sharedStrings.xml']().matchAll(/<si>([\s\S]*?)<\/si>/g)].map((m) => _textos(m[1])) : [];
  // primeira planilha do livro (pela ordem do workbook.xml)
  let alvo = 'xl/worksheets/sheet1.xml';
  try {
    const wb = z['xl/workbook.xml'](), rels = z['xl/_rels/workbook.xml.rels']();
    const rid = (wb.match(/<sheet\b[^>]*\br:id="([^"]+)"/) || [])[1];
    const alvoRel = rid && (rels.match(new RegExp(`<Relationship\\b[^>]*Id="${rid}"[^>]*Target="([^"]+)"`)) || rels.match(new RegExp(`<Relationship\\b[^>]*Target="([^"]+)"[^>]*Id="${rid}"`)) || [])[1];
    if (alvoRel) alvo = alvoRel.startsWith('/') ? alvoRel.slice(1) : `xl/${alvoRel}`;
  } catch (_) {}
  if (!z[alvo]) alvo = Object.keys(z).filter((k) => /^xl\/worksheets\/sheet\d+\.xml$/.test(k)).sort()[0];
  if (!alvo) throw new Error('a planilha está vazia');
  const linhas = [];
  for (const m of z[alvo]().matchAll(/<row\b[^>]*>([\s\S]*?)<\/row>/g)) {
    const lin = [];
    for (const c of m[1].matchAll(/<c\b([^>]*?)(?:\/>|>([\s\S]*?)<\/c>)/g)) {
      const at = c[1], corpo = c[2] || '';
      const ref = (at.match(/\br="([A-Z]+\d+)"/) || [])[1];
      const tipo = (at.match(/\bt="(\w+)"/) || [])[1] || '';
      const v = (corpo.match(/<v>([\s\S]*?)<\/v>/) || [])[1];
      let txt = '';
      if (tipo === 's') txt = compart[+v] || '';
      else if (tipo === 'inlineStr') txt = _textos(corpo);
      else if (v != null) txt = _ent(v);
      lin[ref ? _col(ref) : lin.length] = { t: txt, num: !tipo || tipo === 'n' };
    }
    linhas.push(Array.from(lin, (x) => x || { t: '', num: false }));
  }
  return linhas;
}

module.exports = { lerXlsx };
