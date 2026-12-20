'use strict';
// Débitos e DAE · SEFAZ-AC (sefazonline.ac.gov.br) — submódulo de "Débitos e DARE" (pedido do Rafael, 19/12/2026).
//
// • Entra no Sefaz Online com o login e a senha do portal que o ADMIN cadastra no sistema (coleção portais_cred, que só o
//   Admin grava e só quem tem o módulo Débitos e DARE lê). A senha nunca fica no código nem no log.
// • Percorre as empresas de "Selecione um contribuinte" e, em cada uma: fecha o aviso de Autorregularização com
//   "Lembrar depois" (NUNCA clica em "Acessar Autorregularização"), abre Conta Corrente › Débitos Vencidos e a Vencer
//   (Situação do Débito: Todos) e lê os débitos em aberto.
// • "Gerar": para cada débito escolhido, Emitir DAE e Relação Analítica, salvos na pasta do cliente › Relatórios › ano ›
//   mês do VENCIMENTO, com os nomes que a equipe usa:
//     ICMS Antecipação Parcial Vcto 29-12-2026 - ELTON AC.pdf          (histórico "Antec. s/ Encer")
//     ICMS Substituição Tributária Vcto 29-12-2026 - ELTON AC.pdf       (histórico "Antec. c/ Encer")
//     Extrato Analitico ICMS AC DAE Vcto 29-12-2026 - ELTON AC.pdf      (um por processo e vencimento)
//   Sem a pasta do cliente, pergunta onde salvar (uma vez por empresa).
// • Consulta automática 2x ao dia (09:00 e 15:00, todos os dias), no primeiro FiscoCont+ aberto de quem tem o módulo: a vez
//   de cada horário fica na nuvem (agenda_sefin/<AAAAMMDD>_<HHMM>_ac) e só um computador consulta. A consulta automática
//   só LÊ os débitos (não gera DAE). O resultado fica na nuvem (dae_ac/_atual), e toda a equipe vê a mesma lista.
// • Passo a passo em dae_ac_log.txt e print da tela em dae_ac_falha.png (pasta de dados do FiscoCont+) quando algo não abre.

const fs = require('fs');
const os = require('os');
const path = require('path');
const { BrowserWindow, session } = require('electron');
const auth = require('./auth');
const pastaCliente = require('./pasta_cliente');

const URL_LOGIN = 'https://sefazonline.ac.gov.br/sefazonline/app.sistemabase.login';
const URL_CC = 'https://sefazonline.ac.gov.br/sefazonline/app.wmcontacorrente';
const URL_PAINEL = 'https://sefazonline.ac.gov.br/sefazonline/app.dashboardsefaz';
let _credAtual = null;   // só em memória, durante a consulta (para entrar de novo se o portal derrubar a sessão)
const HOST = /(^|\.)sefazonline\.ac\.gov\.br$/i;
const PARTICAO = 'persist:sefaz_ac';
const MODULO = 'fiscal-dare';
const COL_CRED = 'portais_cred';
const DOC_CRED = 'sefaz_ac';
const COL_DADOS = 'dae_ac';            // dae_ac/_atual: última consulta (a equipe toda vê a mesma)
const COL_AGENDA = 'agenda_sefin';     // vez de cada horário da consulta automática
const HORARIOS = ['09:00', '15:00'];   // consulta automática, todos os dias (hora do computador)
const JANELA_MAX_MIN = 120;            // cada horário vale até o próximo (no máximo 2 h)
const PRAZO_MIN = 40;                  // quem pegou a vez e não terminou nesse tempo perde a vez

let D = null;            // { userData(), notificar(canal, dados), escolherPasta(nomeEmpresa) }
let W = null;
let _ocupado = false;
let _baixa = null;       // { arq, resolve, reject } do próximo download
let _auto = false;
let _timer = null;
const _sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const _so = (s) => String(s || '').replace(/\D/g, '');

function init(deps) {
  D = deps;
  if (_timer) clearInterval(_timer);
  _timer = setInterval(() => { tick().catch(() => {}); }, 60 * 1000);
  setTimeout(() => { tick().catch(() => {}); }, 45 * 1000);
}
function podeUsar(s = auth.sessao()) {
  if (!s) return false;
  if (s.perfil === 'admin') return true;
  return Array.isArray(s.modulos) ? s.modulos.includes(MODULO) : s.perfil === 'fiscal';
}
function _admin() { const s = auth.sessao(); return !!(s && s.perfil === 'admin'); }
function _exige() { if (!podeUsar()) throw new Error('Sem acesso ao módulo Débitos e DARE.'); }
function _fs() { const db = auth.db(); if (!db) throw new Error('Entre com o seu usuário.'); return { db, f: auth.fsMod() }; }
function _prog(txt, extra) { try { D.notificar('daeac:progresso', { txt, ...(extra || {}) }); } catch (_) {} }
function _arqDados() { return path.join(D.userData(), 'dae_ac.json'); }
function _logArq() { return path.join(D.userData(), 'dae_ac_log.txt'); }
function log(t) { try { fs.appendFileSync(_logArq(), `[${new Date().toLocaleString('pt-BR')}] ${t}\n`); } catch (_) {} }

// ------------------------------------------------------------------ login do portal (só o Admin grava)
async function _cred() {
  const { db, f } = _fs();
  const s = await f.getDoc(f.doc(db, COL_CRED, DOC_CRED));
  return s.exists() ? s.data() : null;
}
async function estado() {
  _exige();
  let c = null;
  try { c = await _cred(); } catch (_) {}
  const d = await _lerDados();
  const adm = _admin();
  return { configurado: !!(c && c.login && c.senha), loginMascara: adm && c && c.login ? String(c.login).replace(/^(\d{3})\d+(\d{2})$/, '$1.***.***-$2') : '',
    atualizadoEm: adm && c ? c.em || '' : '', atualizadoPor: adm && c ? c.por || '' : '', admin: adm, dados: d, ocupado: _ocupado, auto: _auto,
    horarios: HORARIOS, proximo: proximo() };
}
// última consulta: na nuvem (a equipe toda vê a mesma); se a nuvem falhar, a cópia deste computador
async function _lerDados() {
  try { const { db, f } = _fs(); const s = await f.getDoc(f.doc(db, COL_DADOS, '_atual')); if (s.exists()) return s.data(); } catch (_) {}
  try { return JSON.parse(fs.readFileSync(_arqDados(), 'utf-8')); } catch (_) { return null; }
}
async function _gravaDados(res) {
  try { fs.writeFileSync(_arqDados(), JSON.stringify(res)); } catch (_) {}
  try { const { db, f } = _fs(); await f.setDoc(f.doc(db, COL_DADOS, '_atual'), JSON.parse(JSON.stringify(res))); }
  catch (e) { log(`não gravei na nuvem: ${e.message || e}`); }
}
async function salvarLogin({ login, senha } = {}) {
  if (!_admin()) throw new Error('Só o Admin cadastra o login do portal da SEFAZ-AC.');
  login = String(login || '').trim();
  if (!login || !senha) throw new Error('Informe o login e a senha do portal.');
  const { db, f } = _fs();
  const s = auth.sessao() || {};
  await f.setDoc(f.doc(db, COL_CRED, DOC_CRED), { login, senha: String(senha), em: new Date().toISOString(), por: s.nome || s.email || '' });
  return { ok: true };
}

// ------------------------------------------------------------------ janela do robô
function _janela(mostrar) {
  if (W && !W.isDestroyed()) { if (mostrar) { W.setPosition(80, 60); W.show(); } return W; }
  const ses = session.fromPartition(PARTICAO);
  if (!ses.__daeac) {
    ses.__daeac = true;
    // o DAE e a Relação Analítica são PDF: com o leitor de PDF desligado (plugins: false) viram download, que vai para o arquivo esperado
    ses.on('will-download', (_e, item) => {
      const b = _baixa;
      if (!b) { log(`download sem destino ignorado: ${item.getFilename()}`); item.cancel(); return; }
      _baixa = null;
      item.setSavePath(b.arq);
      item.once('done', (_ev, st) => { if (st === 'completed') b.resolve(b.arq); else b.reject(new Error(`o download do PDF não terminou (${st})`)); });
    });
  }
  // Sem "Mostrar a janela": a janela fica ABERTA fora da área visível da tela, e não escondida. Escondida, o Chromium pausa as
  // animações e a página vê "aba oculta", e a lista "Selecione um contribuinte" do portal não chega a aparecer.
  W = new BrowserWindow({ width: 1280, height: 900, show: false, title: 'Sefaz Online · Acre (FiscoCont+)', autoHideMenuBar: true,
    ...(mostrar ? {} : { x: -20000, y: -20000, skipTaskbar: true, focusable: false }),
    webPreferences: { partition: PARTICAO, contextIsolation: true, nodeIntegration: false, sandbox: true, plugins: false, backgroundThrottling: false } });
  if (mostrar) W.show(); else W.showInactive();
  W.webContents.setWindowOpenHandler(({ url }) => {
    log(`nova janela: ${String(url).split('?')[0]}`);
    if (url && !/^about:/i.test(url)) _novaJanelaUrl = url;
    return { action: 'allow', overrideBrowserWindowOptions: { show: false, webPreferences: { partition: PARTICAO, sandbox: true, plugins: false, backgroundThrottling: false } } };
  });
  W.webContents.on('did-create-window', (cw) => { setTimeout(() => { try { if (!cw.isDestroyed()) cw.close(); } catch (_) {} }, 60000); });
  W.on('closed', () => { W = null; });
  return W;
}
async function _vai(url, ms = 45000) {
  const w = _janela();
  await Promise.race([w.loadURL(url).catch((e) => log(`carregar ${url}: ${e.message}`)), _sleep(ms)]);
  await _sleep(1200);
}
// roda no quadro principal e, se não achar nada lá, nos quadros internos (o portal pode abrir telas dentro de iframes)
async function _js(code) {
  const w = _janela();
  const r = await w.webContents.executeJavaScript(code, true);
  if (r && !(typeof r === 'object' && r.erro)) return r;
  let frames = [];
  try { frames = w.webContents.mainFrame.framesInSubtree.filter((f) => f !== w.webContents.mainFrame); } catch (_) {}
  for (const f of frames) {
    try { const x = await f.executeJavaScript(code, true); if (x && !(typeof x === 'object' && x.erro)) return x; } catch (_) {}
  }
  return r;
}
// Clique "de verdade": o mouse do sistema clica no centro do elemento (o portal ignora cliques simulados por script).
// 'acha' é um trecho JS que devolve o elemento (com __fc disponível). Só no quadro principal.
async function _clicaReal(acha, rot) {
  const w = _janela(); const wc = w.webContents;
  await _sleep(150);
  const c = await wc.executeJavaScript(`(() => { ${JS_BASE} const el = (() => { ${acha} })(); return __fc.centro(el); })()`, true).catch(() => null);
  if (!c) return null;
  await _sleep(250);   // o scroll terminar
  const c2 = await wc.executeJavaScript(`(() => { ${JS_BASE} const el = (() => { ${acha} })(); if (!el) return null; const r = el.getBoundingClientRect();
    return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }; })()`, true).catch(() => null) || c;
  const ev = (type, extra = {}) => { try { wc.sendInputEvent({ type, x: c2.x, y: c2.y, ...extra }); } catch (_) {} };
  ev('mouseEnter'); ev('mouseMove'); await _sleep(120);
  ev('mouseDown', { button: 'left', clickCount: 1 }); await _sleep(70);
  ev('mouseUp', { button: 'left', clickCount: 1 });
  if (rot) log(`clique real em ${rot}: ${c.tag} "${c.txt}" (${c2.x},${c2.y})`);
  return c;
}
// clique real no elemento com esse texto; se não achar no quadro principal, o clique simulado (procura também nos iframes)
async function _clicaTexto(rx, sel) {
  const c = await _clicaReal(`return __fc.acha(${JSON.stringify(rx)}, ${JSON.stringify(sel || '')} || undefined);`, `"${rx.replace(/\\[sS]\*|\^|\$/g, '')}"`);
  if (c) return c.txt;
  return _js(jsClicaTexto(rx, sel)).catch(() => null);
}
// aviso de autorregularização: SEMPRE "Lembrar depois" (nunca "Acessar Autorregularização")
async function _aviso() {
  const c = await _clicaReal(`return __fc.acha('^\\\\s*lembrar depois\\\\s*$', 'button,a');`, '"Lembrar depois"');
  if (c) { await _sleep(900); return 'lembrar'; }
  return _js(JS_AVISO).catch(() => null);
}
// o que a tela mostra (vai para o log quando algo não abre: ajuda a ajustar o robô ao portal)
async function _dump(rot) {
  const code = `(() => { const t = (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ');
    return { url: location.href.split('?')[0], tabelas: document.querySelectorAll('table').length, tr: document.querySelectorAll('tr').length,
      linhas: document.querySelectorAll('[role=row]').length, ies: (t.match(/\\d{2}\\.\\d{3}\\.\\d{3}\\/\\d{3}-\\d{2}/g) || []).length,
      iframes: document.querySelectorAll('iframe').length, texto: t.slice(0, 900),
      alvo: (() => { const el = [...document.querySelectorAll('a,button,span,div,li,p,input')].filter((x) => /selecione um contribuinte/i.test(x.innerText || x.value || x.placeholder || '')).sort((a, b) => (a.innerText || '').length - (b.innerText || '').length)[0];
        const out = []; let x = el; for (let i = 0; x && i < 5; i++, x = x.parentElement) out.push(x.tagName + (x.id ? '#' + x.id : '') + (x.className && typeof x.className === 'string' ? '.' + x.className.trim().split(/\\s+/).join('.') : '') + [...x.attributes].filter((a) => /^(data-|role|aria-|onclick|href)/.test(a.name)).map((a) => '[' + a.name + '=' + String(a.value).slice(0, 60) + ']').join(''));
        return out.join(' < '); })() }; })()`;
  try {
    const w = _janela();
    const fr = [w.webContents.mainFrame, ...w.webContents.mainFrame.framesInSubtree.filter((f) => f !== w.webContents.mainFrame)];
    for (const [i, f] of fr.entries()) { const d = await f.executeJavaScript(code, true).catch((e) => ({ erro: e.message })); log(`[${rot}] quadro ${i}: ${JSON.stringify(d)}`); }
  } catch (e) { log(`[${rot}] dump: ${e.message}`); }
}
async function _espera(code, ms, passo = 700) {
  const ate = Date.now() + ms;
  while (Date.now() < ate) {
    const r = await _js(code).catch(() => null);
    if (r) return r;
    await _sleep(passo);
  }
  return null;
}
async function _print(nome) {
  try { const img = await _janela().webContents.capturePage(); fs.writeFileSync(path.join(D.userData(), nome), img.toPNG()); } catch (_) {}
}

// funções que rodam na página (procuram pelo TEXTO visível: o portal não tem ids estáveis)
const JS_BASE = `
window.__fc = window.__fc || {};
__fc.vis = (el) => { if (!el) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
__fc.txt = (el) => (el.innerText || el.value || '').replace(/\\s+/g, ' ').trim();
__fc.acha = (rx, sel) => { const re = new RegExp(rx, 'i'); const els = [...document.querySelectorAll(sel || 'button,a,[role=button],li,span,div,td,label,input[type=button],input[type=submit]')]
  .filter((el) => __fc.vis(el) && re.test(__fc.txt(el)));
  els.sort((a, b) => __fc.txt(a).length - __fc.txt(b).length); return els[0] || null; };
__fc.clica = (el) => { if (!el) return false; el.scrollIntoView({ block: 'center' }); const r = el.getBoundingClientRect();
  const o = { bubbles: true, cancelable: true, view: window, clientX: r.left + r.width / 2, clientY: r.top + r.height / 2, button: 0, pointerId: 1, pointerType: 'mouse', isPrimary: true };
  ['pointerover', 'pointerenter', 'mouseover', 'mouseenter', 'pointerdown', 'mousedown'].forEach((t) => el.dispatchEvent(t.startsWith('pointer') ? new PointerEvent(t, o) : new MouseEvent(t, o)));
  try { el.focus && el.focus(); } catch (_) {}
  ['pointerup', 'mouseup', 'click'].forEach((t) => el.dispatchEvent(t.startsWith('pointer') ? new PointerEvent(t, o) : new MouseEvent(t, o))); return true; };
// centro do elemento na tela (para o clique "de verdade", com o mouse do sistema)
__fc.centro = (el) => { if (!el) return null; el.scrollIntoView({ block: 'center', inline: 'center' }); const r = el.getBoundingClientRect();
  if (!r.width || !r.height) return null; return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2), txt: __fc.txt(el).slice(0, 60), tag: el.tagName }; };
__fc.poe = (el, v) => { const p = Object.getPrototypeOf(el); const d = Object.getOwnPropertyDescriptor(p, 'value'); d.set.call(el, v); el.dispatchEvent(new Event('input', { bubbles: true })); el.dispatchEvent(new Event('change', { bubbles: true })); el.dispatchEvent(new Event('blur', { bubbles: true })); };
true;`;
const jsClicaTexto = (rx, sel) => `(() => { ${JS_BASE} const el = __fc.acha(${JSON.stringify(rx)}, ${JSON.stringify(sel || '')} || undefined); return __fc.clica(el) ? __fc.txt(el).slice(0, 80) : null; })()`;
const JS_ESTADO = `(() => { ${JS_BASE} const t = document.body ? document.body.innerText : '';
  const senha = [...document.querySelectorAll('input[type=password]')].find(__fc.vis);
  return { url: location.href, login: !!senha, logado: /Selecione um contribuinte|M[óo]dulos/i.test(t) && !senha,
    erro: (t.match(/(usu[áa]rio|senha|cpf)[^\\n]{0,60}(inv[áa]lid|incorret|n[ãa]o confere|bloquead)[^\\n]{0,40}/i) || [''])[0],
    captcha: !!document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], .g-recaptcha, .h-captcha'),
    contrib: ((document.body.innerText.match(/\\b(\\d{2}\\.\\d{3}\\.\\d{3}\\/\\d{3}-\\d{2})\\s*-\\s*([^\\n]+)/) || [])[1]) || '' }; })()`;
const jsLogin = (login, senha) => `(() => { ${JS_BASE}
  const ins = [...document.querySelectorAll('input')].filter(__fc.vis);
  const pw = ins.find((i) => i.type === 'password');
  const us = ins.find((i) => i !== pw && /cpf|login|usu/i.test((i.placeholder || '') + ' ' + (i.name || '') + ' ' + (i.id || ''))) || ins.find((i) => i !== pw && (i.type === 'text' || i.type === 'tel' || !i.type));
  if (!pw || !us) return { erro: 'não achei os campos de login e senha' };
  __fc.poe(us, ${JSON.stringify(login)}); __fc.poe(pw, ${JSON.stringify(senha)});
  const bt = __fc.acha('^\\\\s*acessar\\\\s*$', 'button,input[type=submit],input[type=button],a');
  if (!bt) return { erro: 'não achei o botão Acessar' };
  setTimeout(() => __fc.clica(bt), 300); return { ok: true }; })()`;
// Grade genérica: o portal pode montar as listas com <table> ou com <div> (grade de componentes). Acha a linha de
// cabeçalho pelos títulos das colunas e encaixa cada texto da linha na coluna pela posição na tela.
const JS_GRADE = `
__fc.own = (el) => [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(' ').replace(/\\s+/g, ' ').trim();
__fc.folhas = () => [...document.querySelectorAll('body *')].filter((el) => !/^(SCRIPT|STYLE|OPTION|SELECT|NOSCRIPT)$/.test(el.tagName) && __fc.own(el) && __fc.vis(el))
  .map((el) => { const c = el.closest('td,th,[role=gridcell],[role=cell],[role=columnheader]') || el; return { el, t: __fc.own(el), r: el.getBoundingClientRect(), c: c.getBoundingClientRect() }; });
__fc.grade = (cols, chaveCol, chaveRx) => {
  const fs = __fc.folhas();
  const cands = fs.filter((f) => cols[chaveCol].test(f.t));
  let melhor = null;
  for (const h of cands) {
    const cab = { [chaveCol]: h.c };
    let n = 0;
    for (const [k, rx] of Object.entries(cols)) {
      if (k === chaveCol) continue;
      const o = fs.find((f) => rx.test(f.t) && Math.abs(f.r.top - h.r.top) < 14);
      if (o) { cab[k] = o.c; n++; }
    }
    if (!melhor || n >= melhor.n) melhor = { h, cab, n };
  }
  if (!melhor || melhor.n < 2) return null;
  const { cab } = melhor; const baseY = melhor.h.c.bottom - 1;
  const ck = cab[chaveCol];
  const dentro = (f, r) => { const x = (f.c.left + f.c.right) / 2; return x >= r.left - 2 && x <= r.right + 2; };
  // só o que está dentro da própria lista/tabela (a lista do portal abre por cima do painel, e os números do painel que
  // ficam embaixo dela não podem entrar nas colunas)
  const cand = fs.filter((f) => f.r.top > baseY && chaveRx.test(f.t) && dentro(f, ck));
  if (!cand.length) return [];
  let raiz = melhor.h.el; while (raiz && !raiz.contains(cand[0].el)) raiz = raiz.parentElement;
  const fsR = raiz ? fs.filter((f) => raiz.contains(f.el)) : fs;
  const chaves = cand.filter((f) => !raiz || raiz.contains(f.el)).sort((a, b) => a.r.top - b.r.top);
  const linhas = chaves.map((k, i) => {
    const ant = chaves[i - 1]; const prox = chaves[i + 1]; const meio = (k.r.top + k.r.bottom) / 2;
    const top = ant ? (meio + (ant.r.top + ant.r.bottom) / 2) / 2 : k.c.top - 2;
    const bot = prox ? (meio + (prox.r.top + prox.r.bottom) / 2) / 2 : k.c.bottom + 2;
    const o = { _el: k.el, _top: top, _bot: bot, [chaveCol]: k.t };
    for (const f of fsR) {
      const y = (f.r.top + f.r.bottom) / 2; if (y < top || y > bot) continue;
      for (const [c, r] of Object.entries(cab)) if (dentro(f, r)) { if (c !== chaveCol) o[c] = o[c] ? o[c] + ' ' + f.t : f.t; break; }
    }
    return o;
  });
  return linhas;
};
true;`;
const _G = (corpo) => `(() => { ${JS_BASE} ${JS_GRADE} ${corpo} })()`;
const COLS_LISTA = `{ ie: /^inscri[çc][ãa]o estadual$/i, razao: /^raz[ãa]o social$/i, cnpj: /^cnpj$/i, situacao: /^situa[çc][ãa]o$/i, status: /^status$/i }`;
const RX_IE = `/^\\d{2}\\.\\d{3}\\.\\d{3}\\/\\d{3}-\\d{2}$/`;
// lista "Selecione um contribuinte": linhas com a inscrição estadual 00.000.000/000-00
const JS_LISTA = _G(`const g = __fc.grade(${COLS_LISTA}, 'ie', ${RX_IE}); if (!g || !g.length) return null;
  const vistos = new Set(); const out = [];
  for (const l of g) { if (vistos.has(l.ie)) continue; vistos.add(l.ie);
    out.push({ ie: l.ie, razao: l.razao || '', cnpj: String(l.cnpj || '').replace(/\\D/g, ''), situacao: l.situacao || '', status: l.status || '' }); }
  return out;`);
const jsEscolhe = (ie) => _G(`const g = __fc.grade(${COLS_LISTA}, 'ie', ${RX_IE}); if (!g) return null;
  const l = g.find((x) => x.ie === ${JSON.stringify(ie)}); if (!l) return null;
  const el = l._el; __fc.clica(el.closest('a,button,[role=button],tr,[role=row]') && el.closest('a,button,[role=button]') || el); return true;`);
// carregando? (spinner do portal)
const JS_CARREGANDO = `(() => { ${JS_BASE} return [...document.querySelectorAll('.spinner,.loading,.loader,[class*=spin],[class*=carreg],[class*=loading],.fa-refresh,.fa-spinner,.fa-circle-o-notch')].some(__fc.vis) || null; })()`;
// aviso de autorregularização: só "Lembrar depois" (nunca "Acessar Autorregularização")
const JS_AVISO = `(() => { ${JS_BASE} const b = __fc.acha('^\\\\s*lembrar depois\\\\s*$', 'button,a'); if (b) { __fc.clica(b); return 'lembrar'; }
  const x = [...document.querySelectorAll('.modal.show .close, .modal.show [aria-label=Close], .modal.in .close')].find(__fc.vis); if (x) { __fc.clica(x); return 'fechar'; } return null; })()`;
const JS_SITUACAO_TODOS = `(() => { ${JS_BASE} let n = 0;
  for (const s of document.querySelectorAll('select')) { if (!__fc.vis(s)) continue; const o = [...s.options].find((o) => /^\\s*todos\\s*$/i.test(o.text));
    if (o && s.value !== o.value) { s.value = o.value; s.dispatchEvent(new Event('change', { bubbles: true })); n++; } }
  return n; })()`;
const COLS_DEB = `{ doc: /^n[ºo°.]*\\s*documento$/i, proc: /^processo$/i, venc: /^vencimento$/i, hist: /^hist[óo]rico$/i, princ: /^principal$/i,
  cred: /^cr[ée]dito$/i, multa: /^multa$/i, juros: /^juros$/i, saldo: /^saldo atual$/i, quit: /^quitado\\??$/i }`;
// nº do documento: "109511/2026 Parc:001", mas também outros formatos (parcelamento, dívida ativa: "2024000003 Parc:011")
const RX_DOC = `/^\\d[\\d.\\/-]{2,}(\\s|$)/`;
const JS_DEBITOS = _G(`
  const vazio = /N[ãa]o encontraram-se registros|nenhum registro|n[ãa]o h[áa] d[ée]bitos|quantidade d[ée]bitos:?\\s*0\\b/i.test(document.body.innerText);
  const g = __fc.grade(${COLS_DEB}, 'doc', ${RX_DOC});
  if (!g) return vazio ? { linhas: [], vazio: true } : null;
  const linhas = g.map((l, i) => ({ i, doc: l.doc || '', processo: l.proc || '', venc: ((l.venc || '').match(/\\d{2}\\/\\d{2}\\/\\d{4}/) || [''])[0], hist: l.hist || '',
    principal: l.princ || '', credito: l.cred || '', multa: l.multa || '', juros: l.juros || '', saldo: l.saldo || '', quitado: l.quit || '' }));
  if (!linhas.length && !vazio) return null;
  return { linhas, vazio: !linhas.length };`);
// abre o menu da linha (ícone ☰ à esquerda do Nº Documento) e clica na opção (Emitir DAE / Relação Analítica)
const jsMenuLinha = (doc, opcao) => _G(`
  const g = __fc.grade(${COLS_DEB}, 'doc', ${RX_DOC});
  if (!g) return { erro: 'tabela de débitos não está na tela' };
  const l = g.find((x) => x.doc === ${JSON.stringify(doc)});
  if (!l) return { erro: 'débito não encontrado na tabela' };
  const xDoc = l._el.getBoundingClientRect().left;
  const tr = l._el.closest('tr,[role=row]');
  const cands = [...(tr || document).querySelectorAll('button,a,[role=button],.dropdown-toggle,i,svg,[class*=menu],[class*=bars]')].filter((el) => {
    if (!__fc.vis(el) || el.querySelector('input[type=checkbox]') || el.matches('input')) return false;
    const r = el.getBoundingClientRect(); const y = (r.top + r.bottom) / 2; return r.right <= xDoc && y >= l._top && y <= l._bot; })
    .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);
  const bt = cands[0];
  if (!bt) return { erro: 'não achei o botão do menu da linha' };
  __fc.clica((bt.closest && bt.closest('button,a,[role=button]')) || bt);
  return new Promise((ok) => setTimeout(() => { const it = __fc.acha(${JSON.stringify(opcao)}, 'a,button,li,span,div');
    ok(it && __fc.clica(it) ? { ok: true } : { erro: 'a opção do menu não apareceu' }); }, 900));`);

async function _entrar(cred) {
  _prog('Entrando no Sefaz Online do Acre…');
  await _vai(URL_LOGIN);
  let st = await _js(JS_ESTADO).catch(() => null);
  if (st && st.logado) { log('sessão já aberta'); return; }
  const r = await _js(jsLogin(cred.login, cred.senha)).catch((e) => ({ erro: e.message }));
  if (r && r.erro) { await _print('dae_ac_falha.png'); throw new Error(`Login no portal: ${r.erro}.`); }
  log('login enviado');
  const ate = Date.now() + 40000;
  while (Date.now() < ate) {
    await _sleep(1500);
    st = await _js(JS_ESTADO).catch(() => null);
    if (!st) continue;
    if (st.logado) { log(`logado: ${String(st.url).split('?')[0]}`); return; }
    if (st.captcha) throw new Error('O portal pediu verificação (captcha) no login. Entre uma vez pelo navegador e tente de novo depois.');
    if (st.erro) throw new Error(`O portal recusou o login: "${st.erro}". Peça ao Admin para conferir o login e a senha cadastrados.`);
  }
  await _print('dae_ac_falha.png');
  throw new Error('O login no Sefaz Online do Acre não terminou. O print da tela ficou em "dae_ac_falha.png", na pasta de dados do FiscoCont+.');
}
const JS_ACHA_SELECIONE = `const els = [...document.querySelectorAll('a,button,[role=button],li,span,div,p,h1,h2,h3,h4,h5,h6,input')].filter((x) => __fc.vis(x)
    && /^\\s*(selecione um contribuinte|\\d{2}\\.\\d{3}\\.\\d{3}\\/\\d{3}-\\d{2}\\s*[-–].*)\\s*$/i.test(__fc.txt(x) || x.placeholder || ''));
  els.sort((a, b) => __fc.txt(a).length - __fc.txt(b).length); return els[0] || null;`;
// página de erro do portal ("Forbidden"): aparece quando a empresa escolhida não pode ser acessada com esse login
const JS_RECUSOU = `(() => { const t = ((document.body && document.body.innerText) || '').trim(); return /^(forbidden|403\\b|acesso negado|access denied)/i.test(t) && t.length < 400 || null; })()`;
// volta ao painel inicial do portal (sai de página de erro); se a sessão caiu, entra de novo
async function _voltaPainel() {
  log('voltando ao painel inicial do portal');
  await _vai(URL_PAINEL).catch(() => null);
  await _sleep(2500);
  const st = await _js(JS_ESTADO).catch(() => null);
  if (st && !st.logado && _credAtual) { log('sessão caiu: entrando de novo'); await _entrar(_credAtual); await _sleep(2000); }
  await _aviso();
}
async function _abreLista() {
  if ((await _js(JS_RECUSOU).catch(() => null)) || !(await _js(`(() => { ${JS_BASE} return !!(() => { ${JS_ACHA_SELECIONE} })(); })()`).catch(() => null))) await _voltaPainel();
  await _aviso();
  let l = await _js(JS_LISTA).catch(() => null);
  if (l && l.length) return l;
  // A lista abre ao clicar em "Selecione um contribuinte" (ou no nome da empresa já escolhida) e leva alguns segundos
  // carregando. O portal só reage ao clique de mouse de verdade: 1º no texto, 2º no link/botão em volta, 3º no ícone ao lado.
  const alvos = [
    [JS_ACHA_SELECIONE, 'texto "Selecione um contribuinte"'],
    [`const el = (() => { ${JS_ACHA_SELECIONE} })(); return el && (el.closest('a,button,[role=button],[data-toggle],[data-bs-toggle],li') || el.parentElement);`, 'link em volta'],
    [`const el = (() => { ${JS_ACHA_SELECIONE} })(); if (!el) return null; const p = el.closest('a,button,li,div') || el.parentElement; return p.querySelector('i,svg,img') || p;`, 'ícone ao lado'],
  ];
  for (let tent = 0; tent < alvos.length; tent++) {
    const c = await _clicaReal(alvos[tent][0], alvos[tent][1]);
    if (!c) {   // sem mouse (raro): clique simulado
      const t = await _js(`(() => { ${JS_BASE} const el = (() => { ${alvos[tent][0]} })(); return __fc.clica(el) ? __fc.txt(el).slice(0, 60) : null; })()`).catch(() => null);
      log(`lista de contribuintes: clique simulado ${tent + 1} (${t || 'não achei onde clicar'})`);
    }
    const ate = Date.now() + 30000;
    while (Date.now() < ate) {
      await _sleep(1200);
      l = await _js(JS_LISTA).catch(() => null);
      if (l && l.length) { log(`lista aberta: ${l.length} contribuinte(s)`); return l; }
      if (Date.now() > ate - 20000 && !(await _js(JS_CARREGANDO).catch(() => null))) break;
    }
  }
  await _dump('lista');
  return null;
}
async function _selecionar(emp, tentativa = 1) {
  const st = await _js(JS_ESTADO).catch(() => null);
  if (st && st.contrib === emp.ie) return;
  // Troca de empresa sempre a partir do painel inicial, com a página recém-carregada: trocando de dentro da Conta Corrente,
  // o portal às vezes responde "Forbidden" (a página antiga fica desatualizada para ele), mesmo com a empresa liberada.
  if (st && !/dashboardsefaz/i.test(st.url || '')) { await _vai(URL_PAINEL).catch(() => null); await _sleep(2000); await _aviso(); }
  const l = await _abreLista();
  if (!l) throw new Error('a lista de contribuintes não abriu');
  const achaIe = `const g = __fc.grade(${COLS_LISTA}, 'ie', ${RX_IE}); const l = g && g.find((x) => x.ie === ${JSON.stringify(emp.ie)}); return l ? l._el : null;`;
  // trocou de empresa (o cabeçalho mostra "IE - RAZÃO") ou o portal recusou ("Forbidden")
  const trocou = `(() => { const t = ((document.body && document.body.innerText) || '').trim();
    if (/^(forbidden|403\\b|acesso negado|access denied)/i.test(t) && t.length < 400) return 'recusou';
    return t.includes(${JSON.stringify(emp.ie)} + ' -') || t.includes(${JSON.stringify(emp.ie)} + ' –') || null; })()`;
  const recusou = async () => {
    log(`${emp.ie}: o portal respondeu "Forbidden" (tentativa ${tentativa})`);
    await _voltaPainel();
    const st2 = await _js(JS_ESTADO).catch(() => null);
    if (st2 && st2.contrib === emp.ie) { log(`${emp.ie}: empresa ficou selecionada no painel; seguindo`); return 'ok'; }
    if (tentativa < 2) { await _selecionar(emp, tentativa + 1); return 'ok'; }
    await _print('dae_ac_falha.png');
    throw new Error('o portal da SEFAZ-AC recusou o acesso a esta empresa ("Forbidden") duas vezes. Tente consultar de novo; se continuar, confira se ela abre no portal com esse login.');
  };
  let ok = null;
  if (await _clicaReal(`${JS_GRADE} ${achaIe}`, `empresa ${emp.ie}`)) ok = await _espera(trocou, 15000);
  if (ok === 'recusou') ok = await recusou();
  if (!ok && (await _js(JS_RECUSOU).catch(() => null))) ok = await recusou();
  if (!ok) {
    if (!(await _js(jsEscolhe(emp.ie)))) throw new Error('a empresa não está na lista de contribuintes');
    ok = await _espera(trocou, 20000);
    if (ok === 'recusou') ok = await recusou();
  }
  if (!ok) throw new Error('o portal não trocou para a empresa');
  await _sleep(1500);
  for (let i = 0; i < 3; i++) { const a = await _aviso(); if (!a) break; log(`aviso fechado (${a})`); await _sleep(900); }
}
async function _abreDebitos() {
  await _vai(URL_CC);
  await _aviso();
  if (!(await _js(`/D[ée]bitos Vencidos e a Vencer/i.test(document.body.innerText)`).catch(() => false))) {
    await _clicaTexto('^\\s*m[óo]dulos\\s*$'); await _sleep(900);
    await _clicaTexto('^\\s*conta corrente\\s*$'); await _sleep(2500);
  }
  await _clicaTexto('^\\s*d[ée]bitos vencidos e a vencer\\s*$', 'a,li,span,div,button');
  await _sleep(2500);
  const n = await _js(JS_SITUACAO_TODOS).catch(() => 0);
  if (n) { log(`filtro "Todos" aplicado em ${n} campo(s)`); await _sleep(3000); }
  const r = await _espera(JS_DEBITOS, 25000, 900);
  if (!r && (await _js(JS_RECUSOU).catch(() => null))) { await _print('dae_ac_falha.png'); await _voltaPainel(); throw new Error('o portal da SEFAZ-AC recusou a tela de Débitos desta empresa ("Forbidden"). Tente consultar de novo; se continuar, confira se ela abre no portal com esse login.'); }
  if (!r) { await _print('dae_ac_falha.png'); await _dump('debitos'); throw new Error('a tela de Débitos Vencidos e a Vencer não abriu'); }
  return r.linhas;
}

// ------------------------------------------------------------------ nomes e pasta
const _nomeCurto = (razao) => (String(razao || '').trim().split(/\s+/)[0] || 'EMPRESA').replace(/[\\/:*?"<>|]/g, '').toUpperCase();
function _tipo(hist) {
  const h = String(hist || '');
  if (/s\s*\/\s*encer/i.test(h)) return 'ICMS Antecipação Parcial';
  if (/c\s*\/\s*encer/i.test(h)) return 'ICMS Substituição Tributária';
  return ('ICMS ' + h.replace(/^notif\.?\s*/i, '').replace(/icms\s*/i, '')).replace(/[\\/:*?"<>|]+/g, ' ').replace(/\s+/g, ' ').trim();
}
const _vcto = (v) => { const m = String(v || '').match(/(\d{2})\/(\d{2})\/(\d{4})/); return m ? { txt: `${m[1]}-${m[2]}-${m[3]}`, mes: m[2], ano: m[3] } : null; };
const _pastasEscolhidas = {};
async function _pastaDe(emp, v) {
  const cli = pastaCliente.achar({ nome: emp.razao, cnpj: emp.cnpj });
  if (cli) { const d = pastaCliente.pastaMes(cli.dir, v.ano, v.mes, true); if (d) return d; }
  const k = `${emp.ie}|${v.ano}${v.mes}`;
  if (_pastasEscolhidas[k]) return _pastasEscolhidas[k];
  const d = await D.escolherPasta(`${emp.razao} · vencimento ${v.mes}/${v.ano}`);
  if (!d) throw new Error('pasta não escolhida');
  _pastasEscolhidas[k] = d;
  return d;
}
// mesma guia gerada de novo: substitui o arquivo (o portal devolve o DAE atualizado)
const _semConflito = (arq) => arq;
// endereços dos quadros (iframes) da página e das janelas abertas pelo portal
function _framesUrls() {
  try { const w = _janela(); return w.webContents.mainFrame.framesInSubtree.map((f) => f.url).filter((u) => u && !/^about:|^data:|^chrome/i.test(u)); } catch (_) { return []; }
}
let _novaJanelaUrl = null;   // última janela aberta pelo portal (setWindowOpenHandler)
// Emite o DAE / a Relação Analítica de um débito e salva o PDF em 'arq'.
// O portal mostra o PDF numa janela DENTRO da página (um quadro com o "x" no canto), não como download: o robô pega o
// endereço desse quadro e baixa o PDF com a mesma sessão. Depois recarrega a tela de débitos (fecha a janela de dentro).
async function _baixar(doc, opcao, arq) {
  const w = _janela();
  let feito = null, falhou = null;
  _baixa = { arq, resolve: (a) => { feito = a; }, reject: (e) => { falhou = e; } };
  const antes = new Set(_framesUrls());
  _novaJanelaUrl = null;
  try {
    // marca as opções com esse texto que JÁ estavam na tela (ex.: o botão "Emitir DAE" da barra de cima), para clicar só na do menu da linha
    await _js(`(() => { ${JS_BASE} const re = new RegExp(${JSON.stringify(opcao)}, 'i');
      document.querySelectorAll('a,button,li,span,div').forEach((el) => { if (__fc.vis(el) && re.test(__fc.txt(el))) el.setAttribute('data-fc-antes', '1'); }); return true; })()`).catch(() => null);
    const achaBt = `${JS_GRADE} const g = __fc.grade(${COLS_DEB}, 'doc', ${RX_DOC}); if (!g) return null;
      const l = g.find((x) => x.doc === ${JSON.stringify(doc)}); if (!l) return null;
      const xDoc = l._el.getBoundingClientRect().left; const tr = l._el.closest('tr,[role=row]');
      const c = [...(tr || document).querySelectorAll('button,a,[role=button],.dropdown-toggle,i,svg,[class*=menu],[class*=bars]')].filter((el) => {
        if (!__fc.vis(el) || el.matches('input') || el.querySelector('input')) return false; const r = el.getBoundingClientRect(); const y = (r.top + r.bottom) / 2; return r.right <= xDoc && y >= l._top && y <= l._bot; })
        .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left)[0];
      return c ? ((c.closest && c.closest('button,a,[role=button]')) || c) : null;`;
    const bt = await _clicaReal(achaBt, `menu do débito ${doc}`);
    if (!bt) throw new Error('não achei o botão do menu da linha do débito');
    await _sleep(900);
    // a opção que APARECEU com o clique (a do menu da linha); entre elas, a mais perto do botão
    const achaOp = `const re = new RegExp(${JSON.stringify(opcao)}, 'i');
      const els = [...document.querySelectorAll('a,button,li,span,div')].filter((el) => __fc.vis(el) && re.test(__fc.txt(el)) && !el.closest('[data-fc-antes]') && !el.querySelector('[data-fc-antes]'));
      const d = (el) => { const r = el.getBoundingClientRect(); return Math.hypot(r.left + r.width / 2 - ${bt.x}, r.top + r.height / 2 - ${bt.y}); };
      els.sort((x, y) => d(x) - d(y) || __fc.txt(x).length - __fc.txt(y).length); return els[0] || null;`;
    const op = await _clicaReal(achaOp, 'opção do menu');
    if (!op) throw new Error('o menu da linha não abriu (a opção não apareceu)');
    // espera o PDF: download direto, quadro novo dentro da página ou janela nova
    const ate = Date.now() + 45000;
    let pedido = false;
    while (!feito && !falhou && Date.now() < ate) {
      await _sleep(1000);
      if (pedido) continue;
      const novo = _framesUrls().find((u) => !antes.has(u)) || _novaJanelaUrl;
      if (novo) {
        pedido = true;
        log(`PDF aberto pelo portal em ${String(novo).split('?')[0]}; baixando`);
        try { w.webContents.downloadURL(novo); } catch (e) { falhou = e; }
      }
    }
    if (falhou) throw falhou;
    if (!feito) { log(`quadros na tela: ${JSON.stringify(_framesUrls().map((u) => u.split('?')[0]))}`); throw new Error('o PDF não chegou em 45 s'); }
    return feito;
  } finally {
    if (_baixa && _baixa.arq === arq) _baixa = null;
    if (!feito) await _print('dae_ac_falha.png').catch(() => null);
    // fecha a janela de dentro da página recarregando a tela de débitos (deixa tudo limpo para o próximo)
    try { await _abreDebitos(); } catch (e) { log(`recarregar os débitos: ${e.message}`); }
  }
}

// ------------------------------------------------------------------ execução
// opc: { gerar: [{ ie, doc }] | null, ies: [ie] | null, mostrar: bool }
async function executar(opc = {}) {
  _exige();
  if (_ocupado) throw new Error(_auto ? 'A consulta automática da SEFAZ-AC está rodando agora. Espere terminar (alguns minutos).' : 'Já existe uma consulta da SEFAZ-AC em andamento.');
  const cred = await _cred();
  if (!cred || !cred.login || !cred.senha) throw new Error('O Admin ainda não cadastrou o login do portal da SEFAZ-AC.');
  _ocupado = true;
  try { fs.writeFileSync(_logArq(), ''); } catch (_) {}
  const gerar = Array.isArray(opc.gerar) ? opc.gerar : null;
  const antes = await _lerDados();
  const ses = auth.sessao() || {};
  const res = { quando: new Date().toISOString(), por: opc.auto ? 'Consulta automática' : (ses.nome || ses.email || ''), auto: !!opc.auto,
    maquina: os.hostname(), novos: 0, empresas: [] };
  const conhecidos = new Set();
  ((antes && antes.empresas) || []).forEach((x) => (x.debitos || []).forEach((y) => conhecidos.add(`${x.ie}|${y.doc}`)));
  try {
    opc.mostrar = !!opc.mostrar && _admin() && !opc.auto;      // a equipe nunca vê a tela do portal
    _janela(opc.mostrar);
    log(`início (${opc.auto ? 'automática' : 'manual'}${opc.mostrar ? ', janela visível' : ''})`);
    _credAtual = cred;
    await _entrar(cred);
    await _sleep(2500);
    await _dump('depois do login');
    const lista = await _abreLista();
    if (!lista || !lista.length) { await _print('dae_ac_falha.png'); throw new Error('Não consegui ler a lista "Selecione um contribuinte" do portal. O passo a passo ficou em "dae_ac_log.txt" e o print em "dae_ac_falha.png", na pasta de dados do FiscoCont+: me mande os dois.'); }
    log(`${lista.length} contribuinte(s) na lista: ${lista.map((e) => `${e.ie} ${e.razao} [${[e.situacao, e.status].filter(Boolean).join(' · ')}]`).join(' | ')}`);
    const alvo = lista.filter((e) => (!opc.ies || opc.ies.includes(e.ie)) && (!gerar || gerar.some((g) => g.ie === e.ie)));
    for (const [n, emp] of alvo.entries()) {
      const reg = { ...emp, debitos: [], erro: '' };
      res.empresas.push(reg);
      try {
        _prog(`${n + 1}/${alvo.length} · ${emp.razao}…`);
        await _selecionar(emp);
        const linhas = await _abreDebitos();
        reg.debitos = linhas.filter((l) => !/^\s*sim\s*$/i.test(l.quitado)).map((l) => ({ ...l, tipo: _tipo(l.hist), arquivos: {} }));
        log(`${emp.ie} ${emp.razao}: ${reg.debitos.length} débito(s) em aberto`);
        const ant = antes && (antes.empresas || []).find((x) => x.ie === emp.ie);
        if (ant) for (const d of reg.debitos) { const a = (ant.debitos || []).find((x) => x.doc === d.doc); if (a && a.arquivos) d.arquivos = a.arquivos; }
        if (antes) for (const d of reg.debitos) if (!conhecidos.has(`${emp.ie}|${d.doc}`)) { d.novo = true; res.novos++; }
        if (gerar) {
          const curto = _nomeCurto(emp.razao);
          const extratoFeito = new Set();
          const escolhidos = reg.debitos.filter((d) => gerar.some((g) => g.ie === emp.ie && (g.doc === '*' || g.doc === d.doc)));
          const contaTipo = {};
          for (const d of escolhidos) { const v = _vcto(d.venc); const k = `${d.tipo}|${v && v.txt}`; contaTipo[k] = (contaTipo[k] || 0) + 1; }
          for (const d of escolhidos) {
            const v = _vcto(d.venc);
            if (!v) { d.erro = 'vencimento não reconhecido'; continue; }
            const dir = await _pastaDe(emp, v);
            const extra = contaTipo[`${d.tipo}|${v.txt}`] > 1 ? ` - Doc ${d.doc.replace(/[\\/:*?"<>|]+/g, '-').replace(/\s+/g, ' ')}` : '';
            const fDae = _semConflito(path.join(dir, `${d.tipo} Vcto ${v.txt}${extra} - ${curto} AC.pdf`));
            _prog(`${emp.razao} · DAE ${d.tipo} (vencimento ${d.venc})…`);
            try { await _baixar(d.doc, '^\\s*emitir dae\\s*$', fDae); d.arquivos.dae = fDae; log(`DAE salvo: ${fDae}`); } catch (e) { d.erro = `DAE: ${e.message}`; log(`DAE ${d.doc}: ${e.message}`); }
            await _sleep(1500);
            const kx = `${d.processo}|${v.txt}`;
            const fExt = path.join(dir, `Extrato Analitico ICMS AC DAE Vcto ${v.txt}${extratoFeito.size && !extratoFeito.has(kx) ? ' - Proc ' + d.processo.replace(/[\\/]/g, '-') : ''} - ${curto} AC.pdf`);
            if (!extratoFeito.has(kx)) {
              _prog(`${emp.razao} · Relação Analítica (vencimento ${d.venc})…`);
              try { await _baixar(d.doc, '^\\s*rela[çc][ãa]o anal[íi]tica\\s*$', fExt); d.arquivos.extrato = fExt; extratoFeito.add(kx); log(`extrato salvo: ${fExt}`); }
              catch (e) { d.erro = (d.erro ? d.erro + ' · ' : '') + `Relação Analítica: ${e.message}`; log(`extrato ${d.doc}: ${e.message}`); }
              await _sleep(1500);
            } else d.arquivos.extrato = fExt;
          }
        }
      } catch (e) {
        reg.erro = e.message || String(e);
        log(`${emp.ie}: ${reg.erro}`);
        await _print('dae_ac_falha.png');
      }
      try { D.notificar('daeac:empresa', reg); } catch (_) {}
    }
    // consulta de parte das empresas (só gerar): mantém as demais como estavam
    if ((gerar || opc.ies) && antes && antes.empresas) {
      for (const a of antes.empresas) if (!res.empresas.some((x) => x.ie === a.ie)) res.empresas.push(a);
    }
    await _gravaDados(res);
    _prog('', { fim: true });
    return { ok: true, dados: res };
  } catch (e) {
    log(`erro: ${e.message || e}`);
    _prog('', { fim: true });
    throw e;
  } finally {
    _credAtual = null;
    _ocupado = false;
    _baixa = null;
    if (W && !W.isDestroyed() && !opc.mostrar) { try { W.close(); } catch (_) {} }
  }
}

// ------------------------------------------------------------------ consulta automática (2x ao dia)
const _2 = (n) => String(n).padStart(2, '0');
const _min = (h) => { const [hh, mm] = h.split(':').map(Number); return hh * 60 + mm; };
function _slot(agora = new Date()) {
  const m = agora.getHours() * 60 + agora.getMinutes();
  const hs = HORARIOS.slice().sort((a, b) => _min(a) - _min(b));
  for (const [i, h] of hs.entries()) {
    const fim = Math.min(hs[i + 1] ? _min(hs[i + 1]) : Infinity, _min(h) + JANELA_MAX_MIN);
    if (m >= _min(h) && m < fim) return { h, id: `${agora.getFullYear()}${_2(agora.getMonth() + 1)}${_2(agora.getDate())}_${h.replace(':', '')}_ac` };
  }
  return null;
}
function proximo(agora = new Date()) {
  const m = agora.getHours() * 60 + agora.getMinutes();
  const h = HORARIOS.find((x) => _min(x) > m);
  return h ? `hoje às ${h}` : `amanhã às ${HORARIOS[0]}`;
}
async function _pegarVez(slot) {
  const db = auth.db(); const f = auth.fsMod();
  if (!db || !f || !f.runTransaction) return false;
  const ref = f.doc(db, COL_AGENDA, slot.id);
  const s = auth.sessao() || {};
  const eu = { status: 'rodando', tipo: 'dae_ac', por: s.nome || s.email || '', maquina: os.hostname(), em: new Date().toISOString() };
  try {
    return await f.runTransaction(db, async (t) => {
      const d = await t.get(ref);
      if (d.exists()) {
        const x = d.data();
        if (x.status === 'ok') return false;
        const idadeMin = (Date.now() - Date.parse(x.em || 0)) / 60000;
        if (x.status === 'rodando' && idadeMin < PRAZO_MIN) return false;
        if (x.status === 'erro' && idadeMin < 10) return false;
        if ((x.tentativas || 0) >= 3) return false;
        t.set(ref, { ...eu, tentativas: (x.tentativas || 0) + 1 });
        return true;
      }
      t.set(ref, { ...eu, tentativas: 1 });
      return true;
    });
  } catch (_) { return false; }
}
async function _marca(slot, dados) {
  try { const db = auth.db(); const f = auth.fsMod(); await f.setDoc(f.doc(db, COL_AGENDA, slot.id), { ...dados, fimEm: new Date().toISOString() }, { merge: true }); } catch (_) {}
}
async function tick() {
  if (!D || _ocupado || _auto) return;
  const s = auth.sessao();
  if (!s || !podeUsar(s)) return;
  const slot = _slot();
  if (!slot) return;
  let c = null;
  try { c = await _cred(); } catch (_) { return; }
  if (!c || !c.login || !c.senha) return;
  if (!(await _pegarVez(slot))) return;                // outro computador já fez (ou está fazendo)
  _auto = true;
  const res = { status: 'ok' };
  try {
    log(`consulta automática das ${slot.h}`);
    try { D.notificar('daeac:auto', { inicio: true }); } catch (_) {}
    const r = await executar({ auto: true });
    const emps = (r.dados && r.dados.empresas) || [];
    res.empresas = emps.length; res.novos = (r.dados && r.dados.novos) || 0; res.erros = emps.filter((x) => x.erro).length;
    if (emps.length && res.erros === emps.length) res.status = 'erro';
  } catch (e) { res.status = 'erro'; res.erro = String(e.message || e).slice(0, 200); }
  finally {
    await _marca(slot, res);
    _auto = false;
    try { D.notificar('daeac:auto', { fim: true, ...res }); } catch (_) {}
  }
}

// diagnóstico da última consulta (só o Admin): o passo a passo para copiar e colar, sem CPF (a senha nunca vai para o log)
function diagnostico() {
  if (!_admin()) throw new Error('Só o Admin vê o diagnóstico.');
  let t = '';
  try { t = fs.readFileSync(_logArq(), 'utf-8'); } catch (_) {}
  t = t.replace(/\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b/g, '***.***.***-**');
  if (t.length > 30000) t = '…' + t.slice(-30000);
  const print = path.join(D.userData(), 'dae_ac_falha.png');
  return { log: t || '(vazio: ainda não houve consulta neste computador)', arqLog: _logArq(), print: fs.existsSync(print) ? print : '' };
}

module.exports = { init, podeUsar, estado, salvarLogin, executar, proximo, diagnostico, HOST };
