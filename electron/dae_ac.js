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
  if (W && !W.isDestroyed()) { if (mostrar) W.show(); return W; }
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
  W = new BrowserWindow({ width: 1280, height: 900, show: !!mostrar, title: 'Sefaz Online · Acre (FiscoCont+)', autoHideMenuBar: true,
    webPreferences: { partition: PARTICAO, contextIsolation: true, nodeIntegration: false, sandbox: true, plugins: false } });
  W.webContents.setWindowOpenHandler(({ url }) => {
    log(`nova janela: ${String(url).split('?')[0]}`);
    return { action: 'allow', overrideBrowserWindowOptions: { show: false, webPreferences: { partition: PARTICAO, sandbox: true, plugins: false } } };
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
async function _js(code) { const w = _janela(); return w.webContents.executeJavaScript(code, true); }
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
__fc.clica = (el) => { if (!el) return false; el.scrollIntoView({ block: 'center' }); ['mouseover', 'mousedown', 'mouseup', 'click'].forEach((t) => el.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true, view: window }))); return true; };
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
// tabela "Selecione um contribuinte": linhas com a inscrição estadual 00.000.000/000-00
const JS_LISTA = `(() => { ${JS_BASE} const re = /^\\d{2}\\.\\d{3}\\.\\d{3}\\/\\d{3}-\\d{2}$/;
  const out = []; const vistos = new Set();
  for (const tr of document.querySelectorAll('tr')) {
    if (!__fc.vis(tr)) continue;
    const tds = [...tr.querySelectorAll('td')].map((td) => __fc.txt(td));
    const i = tds.findIndex((x) => re.test(x)); if (i < 0) continue;
    const ie = tds[i]; if (vistos.has(ie)) continue; vistos.add(ie);
    const cnpj = tds.find((x) => /\\d{2}\\.?\\d{3}\\.?\\d{3}\\/?\\d{4}-?\\d{2}/.test(x)) || '';
    out.push({ ie, razao: tds[i + 1] || '', cnpj: cnpj.replace(/\\D/g, ''), situacao: tds[i + 3] || '', resto: tds.slice(i + 2).join(' | ') });
  }
  return out.length ? out : null; })()`;
const jsEscolhe = (ie) => `(() => { ${JS_BASE}
  for (const tr of document.querySelectorAll('tr')) {
    if (!__fc.vis(tr)) continue;
    const td = [...tr.querySelectorAll('td')].find((x) => __fc.txt(x) === ${JSON.stringify(ie)});
    if (td) { const a = td.querySelector('a,button,span') || td; __fc.clica(a); return true; }
  } return null; })()`;
// aviso de autorregularização: só "Lembrar depois" (nunca "Acessar Autorregularização")
const JS_AVISO = `(() => { ${JS_BASE} const b = __fc.acha('^\\\\s*lembrar depois\\\\s*$', 'button,a'); if (b) { __fc.clica(b); return 'lembrar'; }
  const x = [...document.querySelectorAll('.modal.show .close, .modal.show [aria-label=Close], .modal.in .close')].find(__fc.vis); if (x) { __fc.clica(x); return 'fechar'; } return null; })()`;
const JS_SITUACAO_TODOS = `(() => { ${JS_BASE} let n = 0;
  for (const s of document.querySelectorAll('select')) { if (!__fc.vis(s)) continue; const o = [...s.options].find((o) => /^\\s*todos\\s*$/i.test(o.text));
    if (o && s.value !== o.value) { s.value = o.value; s.dispatchEvent(new Event('change', { bubbles: true })); n++; } }
  return n; })()`;
const JS_DEBITOS = `(() => { ${JS_BASE}
  const tab = [...document.querySelectorAll('table')].find((t) => __fc.vis(t) && /N[ºo°]\\s*Documento/i.test(t.innerText) && /Vencimento/i.test(t.innerText));
  const vazio = /N[ãa]o encontraram-se registros|nenhum registro/i.test(document.body.innerText);
  if (!tab) return vazio ? { linhas: [], vazio: true } : null;
  const cab = [...tab.querySelectorAll('thead th, tr:first-child th')].map((th) => __fc.txt(th).toLowerCase());
  const col = (rx) => cab.findIndex((c) => rx.test(c));
  const ix = { doc: col(/documento/), proc: col(/processo/), venc: col(/vencimento/), hist: col(/hist/), princ: col(/principal/), cred: col(/cr[ée]dito/),
    multa: col(/multa/), juros: col(/juros/), saldo: col(/saldo/), quit: col(/quitado/) };
  const linhas = [];
  [...tab.querySelectorAll('tbody tr')].forEach((tr, i) => {
    const tds = [...tr.querySelectorAll('td')]; if (tds.length < 5) return;
    const g = (k) => ix[k] >= 0 && tds[ix[k]] ? __fc.txt(tds[ix[k]]) : '';
    if (!/\\d/.test(g('doc'))) return;
    linhas.push({ i, doc: g('doc'), processo: g('proc'), venc: g('venc'), hist: g('hist'), principal: g('princ'), credito: g('cred'), multa: g('multa'),
      juros: g('juros'), saldo: g('saldo'), quitado: g('quit') });
  });
  return { linhas, vazio: !linhas.length }; })()`;
// abre o menu da linha (ícone ☰ da primeira coluna) e clica na opção
const jsMenuLinha = (doc, opcao) => `(() => { ${JS_BASE}
  const tab = [...document.querySelectorAll('table')].find((t) => __fc.vis(t) && /N[ºo°]\\s*Documento/i.test(t.innerText));
  if (!tab) return { erro: 'tabela de débitos não está na tela' };
  const tr = [...tab.querySelectorAll('tbody tr')].find((r) => [...r.querySelectorAll('td')].some((td) => __fc.txt(td) === ${JSON.stringify(doc)}));
  if (!tr) return { erro: 'débito não encontrado na tabela' };
  const td0 = tr.querySelector('td');
  const bt = td0.querySelector('button, a, .dropdown-toggle, i, svg, span') || td0;
  __fc.clica((bt.closest && bt.closest('button,a')) || bt);
  return new Promise((ok) => setTimeout(() => { const it = __fc.acha(${JSON.stringify(opcao)}, 'a,button,li,span,div');
    ok(it && __fc.clica(it) ? { ok: true } : { erro: 'a opção do menu não apareceu' }); }, 700)); })()`;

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
async function _abreLista() {
  await _js(JS_AVISO).catch(() => null);
  let l = await _js(JS_LISTA).catch(() => null);
  if (l) return l;
  await _js(jsClicaTexto('^\\s*(selecione um contribuinte|\\d{2}\\.\\d{3}\\.\\d{3}\\/\\d{3}-\\d{2}\\s*-.*)$', 'a,button,span,div,li'));
  l = await _espera(JS_LISTA, 15000);
  return l;
}
async function _selecionar(emp) {
  const st = await _js(JS_ESTADO).catch(() => null);
  if (st && st.contrib === emp.ie) return;
  const l = await _abreLista();
  if (!l) throw new Error('a lista de contribuintes não abriu');
  if (!(await _js(jsEscolhe(emp.ie)))) throw new Error('a empresa não está na lista de contribuintes');
  const ok = await _espera(`(() => { const t = document.body.innerText; return t.includes(${JSON.stringify(emp.ie)} + ' -') || t.includes(${JSON.stringify(emp.ie)} + ' –') || null; })()`, 20000);
  if (!ok) throw new Error('o portal não trocou para a empresa');
  await _sleep(1500);
  for (let i = 0; i < 3; i++) { const a = await _js(JS_AVISO).catch(() => null); if (!a) break; log(`aviso fechado (${a})`); await _sleep(900); }
}
async function _abreDebitos() {
  await _vai(URL_CC);
  await _js(JS_AVISO).catch(() => null);
  if (!(await _js(`/D[ée]bitos Vencidos e a Vencer/i.test(document.body.innerText)`).catch(() => false))) {
    await _js(jsClicaTexto('^\\s*m[óo]dulos\\s*$')); await _sleep(900);
    await _js(jsClicaTexto('^\\s*conta corrente\\s*$')); await _sleep(2500);
  }
  await _js(jsClicaTexto('^\\s*d[ée]bitos vencidos e a vencer\\s*$', 'a,li,span,div,button'));
  await _sleep(2500);
  const n = await _js(JS_SITUACAO_TODOS).catch(() => 0);
  if (n) { log(`filtro "Todos" aplicado em ${n} campo(s)`); await _sleep(3000); }
  const r = await _espera(JS_DEBITOS, 25000, 900);
  if (!r) { await _print('dae_ac_falha.png'); throw new Error('a tela de Débitos Vencidos e a Vencer não abriu'); }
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
async function _baixar(doc, opcao, arq) {
  const p = new Promise((resolve, reject) => { _baixa = { arq, resolve, reject }; setTimeout(() => { if (_baixa && _baixa.arq === arq) { _baixa = null; reject(new Error('o PDF não chegou em 45 s')); } }, 45000); });
  const r = await _js(jsMenuLinha(doc, opcao)).catch((e) => ({ erro: e.message }));
  if (r && r.erro) { _baixa = null; throw new Error(r.erro); }
  return p;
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
    _janela(!!opc.mostrar);
    await _entrar(cred);
    const lista = await _abreLista();
    if (!lista || !lista.length) { await _print('dae_ac_falha.png'); throw new Error('A lista de contribuintes veio vazia.'); }
    log(`${lista.length} contribuinte(s) na lista`);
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
            try { await _baixar(d.doc, '^\\s*emitir dae\\s*$', fDae); d.arquivos.dae = fDae; log(`DAE salvo: ${fDae}`); } catch (e) { d.erro = `DAE: ${e.message}`; log(`DAE ${d.doc}: ${e.message}`); await _print('dae_ac_falha.png'); }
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

module.exports = { init, podeUsar, estado, salvarLogin, executar, proximo, HOST };
