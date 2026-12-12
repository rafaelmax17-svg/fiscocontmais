'use strict';
// Levantamento Contador EMPRESAS-SEFIN — pedido do Rafael, 01/12/2026. Admin e quem o Admin liberar (Usuários › Módulos).
//
// Portal do Contribuinte da SEFIN-RO → "Alteração de contador" (https://portalcontribuinte.sefin.ro.gov.br/app/alteracaocontador/),
// com o e-CPF do contador (a mesma entrada do Fisconforme e dos DAREs):
//   • LEVANTAMENTO: para cada Inscrição Estadual da lista, clica em "Alterar Dados" e lê as INFORMAÇÕES FISCAIS
//     (Data Início da Escrituração e CNPJ/CPF do Contador). Situação: sem contador (vazio) · nosso (o CPF do e-CPF em uso)
//     · outro contador. Só lê.
//   • CADASTRAR: só quando o Admin clica, só nas empresas escolhidas e só onde o CNPJ/CPF do Contador está VAZIO.
//     Preenche a Data Início da Escrituração (padrão 01/01/2026; se já houver uma data, ela fica) e o CPF do contador,
//     clica em "Salvar Alterações" e confere abrindo a empresa de novo. Empresa com outro contador nunca é alterada.
//   • O CPF do contador NÃO fica no código: vem do e-CPF escolhido no Fisconforme (configuração deste computador).
//   • PROCURAÇÕES (antes do levantamento, pedido do Rafael): lê no SSO da SEFIN (sitafe-sso · Procurações) as abas
//     "Proc. Recebidas" (as eletrônicas) e "Proc. Emitidas" (as anteriores, de antes de serem eletrônicas) e cruza com a
//     lista de clientes (planilha carregada pelo Admin): empresa pelo CNPJ completo (cada filial com o seu) ou pela IE;
//     pessoa física pela IE ou pelo CPF. Só vale procuração com status "Válida", sem revogação/renúncia e não vencida.
//     O levantamento do contador só roda para quem tem procuração válida e IE.
//   • A lista de clientes fica só na nuvem (o código é público): nunca no repositório.
// Guarda o resultado na nuvem (coleção contador_sefin: um documento por IE + _meta, _clientes e _procuracoes).

const fs = require('fs');
const path = require('path');
const auth = require('./auth');
const fisc = require('./fisconforme');

const P = fisc.portal;
const URL_ALT = 'https://portalcontribuinte.sefin.ro.gov.br/app/alteracaocontador/';
const HOST_PORTAL = /(^|\.)portalcontribuinte\.sefin\.ro\.gov\.br$/i;
const SSO_PORTAL = [
  'https://sitafesec-sso-int.sefin.ro.gov.br/acesso_externo/acesso_digital?request_url='
    + encodeURIComponent('http://portalcontribuinte.sefin.ro.gov.br/SsoLogin') + '&login_template=default',
  'https://sitafesec-sso-int.sefin.ro.gov.br/acesso_externo/acesso_digital?request_url='
    + encodeURIComponent(URL_ALT) + '&login_template=default',
];
const URL_PROC = 'https://sitafe-sso.sefin.ro.gov.br/acesso_externo/procuracoes/';
const ABAS_PROC = [['recebidas', 'Proc. Recebidas', /proc\.?\s*recebidas/i], ['emitidas', 'Proc. Emitidas', /proc\.?\s*emitidas/i]];
const COL = 'contador_sefin';
const ESPECIAIS = new Set(['_meta', '_clientes', '_procuracoes']);
const CANAL = 'contador:progresso';

let D = null;                 // { userData, notificar(canal, dados) }
function init(deps) { D = deps; }

function _ehAdmin() { const s = auth.sessao(); return !!(s && s.perfil === 'admin'); }
function _exige() { if (!_ehAdmin() && !(D && D.pode && D.pode())) throw new Error('Este módulo não está liberado para você. Peça ao Admin para liberar em Usuários › Módulos.'); }
function _fs() { const db = auth.db(); if (!db) throw new Error('Entre com o seu usuário.'); return { db, f: auth.fsMod() }; }
const _sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const _so = (s) => String(s || '').replace(/\D/g, '');
const _ie0 = (s) => _so(s).replace(/^0+/, '');
const _mesmaIE = (a, b) => !!_ie0(a) && _ie0(a) === _ie0(b);
const _N = (s) => String(s || '').toUpperCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/\s+/g, ' ').trim();
function _prog(txt, extra) { try { D.notificar(CANAL, { txt, ...(extra || {}) }); } catch (_) {} }

// contador em uso = o e-CPF escolhido no Fisconforme (nunca gravado no código)
function contador() {
  const c = P.cfg() || {};
  const cpf = _so(c.cpf);
  return { cpf, nome: c.nome || '', mascara: cpf.length === 11 ? `${cpf.slice(0, 3)}.***.***-${cpf.slice(9)}` : '' };
}

// ------------------------------------------------------------------ ajudantes da janela (a mesma do Fisconforme)
async function _jsF(code, limite = 15000) {
  const w = P.win(); if (!w || w.isDestroyed()) return null;
  let frames = [];
  try { frames = w.webContents.mainFrame.framesInSubtree; } catch (_) { frames = [w.webContents.mainFrame]; }
  for (const fr of frames) {
    try {
      const r = await Promise.race([fr.executeJavaScript(code, true), new Promise((_r, rej) => setTimeout(() => rej(new Error('tempo')), limite))]);
      if (r) return { r, fr };
    } catch (_) {}
  }
  return null;
}
const _noFrame = (fr, code) => Promise.race([fr.executeJavaScript(code, true), new Promise((_r, rej) => setTimeout(() => rej(new Error('a página não respondeu')), 20000))]);
async function _espera(code, ms, passo = 700) {
  const ate = Date.now() + ms;
  while (Date.now() < ate) { const x = await _jsF(code); if (x) return x; await _sleep(passo); }
  return null;
}
async function _print(nome) {
  try { const img = await P.win().webContents.capturePage(); fs.writeFileSync(path.join(D.userData(), nome), img.toPNG()); } catch (_) {}
}

// ------------------------------------------------------------------ scripts das páginas
const JS_BASE = `const limpa = (s) => String(s == null ? "" : s).replace(/\\s+/g, " ").trim();
  const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const selIE = () => [...document.querySelectorAll('select')].find((s) => [...s.options].some((o) => /^\\s*\\d{8,14}\\s*-\\s*\\S/.test(o.textContent)));
  const botao = (re) => [...document.querySelectorAll('input[type=submit], input[type=button], button, a')].filter(vis).find((x) => re.test(limpa(x.value || x.innerText || '')));
  // campo que vem logo depois do rótulo, na ordem da página (o portal usa rótulo em cima e campo embaixo)
  const campo = (re) => {
    const rots = [...document.querySelectorAll('label, td, th, span, div, p, b, strong, dt, h5, h6')]
      .filter((e) => re.test(limpa(e.innerText)) && limpa(e.innerText).length < 80 && !e.querySelector('input, select, textarea'));
    for (const r of rots) {
      const f = [...document.querySelectorAll('input:not([type=hidden]):not([type=button]):not([type=submit]), select, textarea')]
        .find((i) => r.compareDocumentPosition(i) & Node.DOCUMENT_POSITION_FOLLOWING);
      if (f) return f;
    }
    return null;
  };
  const setv = (el, v) => { const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value'); if (d && d.set) d.set.call(el, v); else el.value = v;
    ['input', 'keyup', 'change', 'blur'].forEach((t) => el.dispatchEvent(new Event(t, { bubbles: true }))); };`;

const JS_LISTA = `(() => { ${JS_BASE}
  const s = selIE(); if (!s) return null;
  if (!botao(/^alterar\\s+dados$/i)) return null;
  const ies = [...s.options].map((o) => ({ v: o.value, t: limpa(o.textContent) })).filter((o) => /^\\d{8,14}\\s*-/.test(o.t));
  return ies.length ? { ies } : null; })()`;

const jsAbrir = (v) => `(() => { ${JS_BASE}
  const s = selIE(); if (!s) return { erro: 'a lista de inscrições não apareceu' };
  if (s.value !== ${JSON.stringify(v)}) setv(s, ${JSON.stringify(v)});
  const b = botao(/^alterar\\s+dados$/i); if (!b) return { erro: 'o botão Alterar Dados não apareceu' };
  b.click(); return { ok: true }; })()`;

const RE_DATA = '/^data\\s+in[ií]cio\\s+da\\s+escritura[cç][aã]o\\s*:?$/i';
const RE_CONT = '/^cnpj\\s*\\/\\s*cpf\\s+do\\s+contador\\s*:?$/i';

const JS_FORM = `(() => { ${JS_BASE}
  const t = document.body ? document.body.innerText : '';
  if (!/ALTERA[CÇ][AÃ]O\\s+DE\\s+CONTADOR/i.test(t) || !/CPF\\s+do\\s+Contador/i.test(t)) return null;
  const fd = campo(${RE_DATA}), fc = campo(${RE_CONT});
  const v = (re) => limpa((t.match(re) || [])[1] || '');
  return { form: true,
    ie: v(/Inscri[cç][aã]o Estadual\\s*:?\\s*(\\d{8,14})/i), cnpj: v(/(?:^|\\n)\\s*CNPJ\\s*:?\\s*\\n?\\s*([\\d./-]{14,18})/), razao: v(/Raz[aã]o Social\\s*:?\\s*\\n?\\s*([^\\n]+)/i),
    data: fd ? limpa(fd.value) : '', contador: fc ? limpa(fc.value) : '', achouData: !!fd, achouCont: !!fc,
    bloqueado: !!(fc && (fc.readOnly || fc.disabled)), temSalvar: !!botao(/^salvar\\s+altera[cç](ões|oes)$/i) }; })()`;

// 1º passo do cadastro: confere o formulário, põe a data (só se vazia) e deixa o campo do contador vazio e com o foco.
// O CPF é DIGITADO de verdade depois (webContents.insertText): o portal só reconhece o contador quando o campo recebe
// digitação e perde o foco (a máscara e a busca do contador rodam nesses eventos). Só trocar o valor por script fazia o
// portal responder "Falta de Contador: É necessário informar um contato para sua empresa".
const jsPreparar = (data) => `(() => { ${JS_BASE}
  const fd = campo(${RE_DATA}), fc = campo(${RE_CONT});
  if (!fc) return { erro: 'o campo CNPJ/CPF do Contador não apareceu' };
  if (limpa(fc.value).replace(/\\D/g, '')) return { erro: 'a empresa já tem contador informado — nada foi alterado' };
  if (fc.readOnly || fc.disabled) return { erro: 'o portal não deixa editar o CNPJ/CPF do Contador desta empresa' };
  if (!botao(/^salvar\\s+altera[cç](ões|oes)$/i)) return { erro: 'o botão Salvar Alterações não apareceu' };
  document.querySelectorAll('[data-fc-campo]').forEach((e) => e.removeAttribute('data-fc-campo'));
  if (fd) fd.setAttribute('data-fc-campo', 'data');
  fc.setAttribute('data-fc-campo', 'cont');
  const alvo = fd && !limpa(fd.value) && ${JSON.stringify(data)} ? fd : fc;
  alvo.scrollIntoView({ block: 'center' }); alvo.focus(); if (alvo.select) alvo.select();
  return { ok: true, foco: alvo === fd ? 'data' : 'cont' }; })()`;

// foca um dos campos marcados (para a próxima digitação)
const jsFoca = (qual) => `(() => { const e = document.querySelector('[data-fc-campo="${qual}"]'); if (!e) return null;
  e.focus(); if (e.select) e.select(); return { ok: document.activeElement === e }; })()`;

// tira o foco do campo como uma pessoa faria (dispara blur/focusout/change, inclusive para jQuery) e devolve o que ficou
const jsSair = (qual) => `(() => { const e = document.querySelector('[data-fc-campo="${qual}"]'); if (!e) return null;
  ['change'].forEach((t) => e.dispatchEvent(new Event(t, { bubbles: true })));
  e.blur();
  try { if (window.jQuery) window.jQuery(e).trigger('change').trigger('blur').trigger('focusout'); } catch (_) {}
  return { v: String(e.value || '') }; })()`;

// o que está escrito nas Informações Fiscais (para o passo a passo do log)
const JS_FISCAIS = `(() => { ${JS_BASE}
  const t = [...document.querySelectorAll('input:not([type=hidden]):not([type=button]):not([type=submit]), select, textarea')].filter(vis);
  const labs = [...document.querySelectorAll('label, th, b, strong, span, td')].filter((l) => vis(l) && !l.querySelector('input, select, textarea') && limpa(l.innerText).length < 60);
  const out = [];
  for (const i of t) {
    let r = '';
    for (const l of labs) { if (l.compareDocumentPosition(i) & Node.DOCUMENT_POSITION_FOLLOWING) r = limpa(l.innerText); else break; }
    const v = i.tagName === 'SELECT' ? limpa((i.options[i.selectedIndex] || {}).text) : limpa(i.value);
    if (/contador|escritura|crc|contato|nome|e-?mail|telefone/i.test(r)) out.push(r + ' = ' + (v || '(vazio)') + (i.readOnly ? ' [só leitura]' : ''));
  }
  return { campos: out.slice(0, 15) }; })()`;

// Todos os campos do formulário ligados ao contador, inclusive os ocultos (nome/id/rótulo com contab, contador, crc).
// O portal respondeu "0001 CNPJ/CPF CONTABILISTA - Preenchimento obrigatório" com o CPF digitado no campo visível: o
// valor que vai para o servidor pode estar em outro campo (oculto, preenchido pela busca do contador, ou um segundo
// campo "Contabilista"). Isto mostra no passo a passo exatamente o que vai ser enviado.
const JS_CAMPOS_CONT = `(() => { ${JS_BASE}
  const rot = (i) => { let r = ''; const l = i.id && document.querySelector('label[for="' + i.id + '"]'); if (l) return limpa(l.innerText);
    for (const e of document.querySelectorAll('label, td, th, span, b, strong, div')) { if (e.querySelector('input, select, textarea') || limpa(e.innerText).length > 60) continue;
      if (e.compareDocumentPosition(i) & Node.DOCUMENT_POSITION_FOLLOWING) r = limpa(e.innerText); else break; } return r; };
  const out = [];
  for (const i of document.querySelectorAll('input:not([type=button]):not([type=submit]), select, textarea')) {
    const nm = (i.name || '') + ' ' + (i.id || '') + ' ' + (i.getAttribute('formcontrolname') || '') + ' ' + (i.getAttribute('ng-model') || '');
    const r = i.type === 'hidden' ? '' : rot(i);
    if (!/contab|contador|crc/i.test(nm + ' ' + r)) continue;
    out.push({ nome: limpa(nm), rot: r, tipo: i.type || i.tagName.toLowerCase(), v: String(i.value || ''), vis: vis(i), so: !!(i.readOnly || i.disabled),
      marca: i.getAttribute('data-fc-campo') || '' });
  }
  return { campos: out.slice(0, 20) }; })()`;

// Campo visível, editável e VAZIO de "Contabilista"/"Contador" que não é o que já recebeu o CPF: marca para digitar também.
const JS_MARCA_CONTAB = `(() => { ${JS_BASE}
  document.querySelectorAll('[data-fc-campo="cont2"]').forEach((e) => e.removeAttribute('data-fc-campo'));
  const ja = document.querySelector('[data-fc-campo="cont"]');
  const re = /(cnpj|cpf).{0,6}(contabilista|contador)|(contabilista|contador).{0,6}(cnpj|cpf)/i;
  for (const i of document.querySelectorAll('input:not([type=hidden]):not([type=button]):not([type=submit])')) {
    if (i === ja || !vis(i) || i.readOnly || i.disabled || String(i.value || '').replace(/\D/g, '')) continue;
    const nm = (i.name || '') + ' ' + (i.id || '') + ' ' + (i.getAttribute('formcontrolname') || '') + ' ' + (i.placeholder || '');
    const l = i.id && document.querySelector('label[for="' + i.id + '"]');
    if (re.test(nm) || /contabilista/i.test(nm) || (l && re.test(limpa(l.innerText)))) { i.setAttribute('data-fc-campo', 'cont2'); i.scrollIntoView({ block: 'center' }); return { ok: true, nome: limpa(nm) }; }
  }
  return null; })()`;

const jsClicaSalvar = () => `(() => { ${JS_BASE}
  window.__fcMsgs = [];
  window.alert = (m) => { window.__fcMsgs.push(String(m)); };
  window.confirm = (m) => { window.__fcMsgs.push(String(m)); return true; };
  const b = botao(/^salvar\\s+altera[cç](ões|oes)$/i); if (!b) return { erro: 'o botão Salvar Alterações não apareceu' };
  b.click(); return { ok: true }; })()`;

const JS_POS = `(() => { ${JS_BASE}
  const msgs = (window.__fcMsgs || []).filter(Boolean);
  const avisos = [...document.querySelectorAll('.alert, .error, .erro, .sucesso, .success, .msg, .mensagem, .toast, .swal2-html-container, [role=alert], font[color]')]
    .filter(vis).map((e) => limpa(e.innerText)).filter((x) => x && x.length < 300);
  return { msgs: msgs.concat(avisos).slice(0, 5) }; })()`;

// ------------------------------------------------------------------ procurações (SSO da SEFIN)
// Tabela com as colunas CPF/CNPJ PROCURADOR · NOME/RAZÃO SOCIAL · CPF · CNPJ · IE · DT EXPIRAÇÃO · DT REVOGAÇÃO · DT RENÚNCIA · STATUS.
// As colunas são achadas pelo título (a ordem pode mudar). Devolve também a paginação.
const JS_PROC = `(() => { ${JS_BASE}
  const N = (s) => limpa(s).toUpperCase().normalize('NFD').replace(/[\\u0300-\\u036f]/g, '');
  const txt = document.body ? document.body.innerText : '';
  let alvo = null, m = null, hs = [], hr = null;
  for (const t of document.querySelectorAll('table')) {
    if (!vis(t)) continue;
    hr = t.querySelector('thead tr') || t.querySelector('tr');
    if (!hr) continue;
    hs = [...hr.children].map((c) => N(c.innerText));
    if (!hs.some((h) => /STATUS|SITUACAO/.test(h)) || !hs.some((h) => /^(IE|CNPJ|INSCRICAO)/.test(h))) continue;
    m = {};
    const poe = (k, i) => { if (m[k] == null) m[k] = i; };
    hs.forEach((h, i) => {
      if (/PROCURADOR/.test(h)) poe('proc', i);
      else if (/^NOME|RAZAO/.test(h)) poe('nome', i);
      else if (h === 'CPF') poe('cpf', i);
      else if (h === 'CNPJ') poe('cnpj', i);
      else if (h === 'IE' || /^INSCRICAO/.test(h)) poe('ie', i);
      else if (/EXPIRA/.test(h)) poe('exp', i);
      else if (/REVOGA/.test(h)) poe('rev', i);
      else if (/RENUNCIA/.test(h)) poe('ren', i);
      else if (/STATUS|SITUACAO/.test(h)) poe('status', i);
    });
    alvo = t; break;
  }
  const ativa = [...document.querySelectorAll('.active, [aria-selected=true], [aria-current]')].filter(vis).map((e) => limpa(e.innerText)).filter((x) => x && x.length < 40).join(' | ');
  if (!alvo) {
    const vazio = /procura/i.test(txt) && /nenhum(a)?\\s+(registro|resultado|procura|informa)/i.test(txt);
    return vazio ? { ok: true, linhas: [], vazio: true, url: location.href, ativa } : null;
  }
  const linhas = [...alvo.querySelectorAll('tr')].filter((tr) => tr !== hr).map((tr) => {
    const td = [...tr.children].filter((c) => c.tagName === 'TD');
    if (td.length < 4) return null;
    const v = (k) => (m[k] != null && td[m[k]] ? limpa(td[m[k]].innerText) : '');
    return { proc: v('proc'), nome: v('nome'), cpf: v('cpf'), cnpj: v('cnpj'), ie: v('ie'), exp: v('exp'), rev: v('rev'), ren: v('ren'), status: v('status'),
      cel: td.map((c) => limpa(c.innerText)).join(' | ') };
  }).filter(Boolean);
  const pags = [...document.querySelectorAll('.pagination a[href*="page="], a.page-link[href*="page="]')].map((a) => +(((a.getAttribute('href') || '').match(/page=(\\d+)/) || [])[1] || 1));
  const dt = [...document.querySelectorAll('select[name$="_length"], .dataTables_length select')].filter(vis)[0];
  const prox = [...document.querySelectorAll('a, button, li')].filter(vis).find((e) => /^(pr[oó]xim[oa]|next|seguinte|›|»)$/i.test(limpa(e.innerText || e.getAttribute('aria-label') || '')));
  const proxOff = !prox || prox.disabled || /disabled/.test(prox.className + ' ' + ((prox.parentElement || {}).className || '')) || prox.getAttribute('aria-disabled') === 'true';
  return { ok: true, linhas, hs, url: location.href, ativa, max: pags.length ? Math.max(1, ...pags) : 1,
    dt: dt ? [...dt.options].map((o) => o.value) : null, temProx: !proxOff, assin: linhas.length ? linhas[0].cel + '#' + linhas[linhas.length - 1].cel : '' }; })()`;

const JS_PROC_TUDO = `(() => { ${JS_BASE}
  const dt = [...document.querySelectorAll('select[name$="_length"], .dataTables_length select')].filter(vis)[0];
  if (!dt) return false;
  const vs = [...dt.options].map((o) => o.value);
  const alvo = vs.includes('-1') ? '-1' : vs.slice().sort((a, b) => (+b) - (+a))[0];
  if (!alvo || dt.value === alvo) return false;
  setv(dt, alvo); return true; })()`;

const JS_PROC_PROX = `(() => { ${JS_BASE}
  const p = [...document.querySelectorAll('a, button, li')].filter(vis).find((e) => /^(pr[oó]xim[oa]|next|seguinte|›|»)$/i.test(limpa(e.innerText || e.getAttribute('aria-label') || '')));
  if (!p) return false; (p.querySelector('a, button') || p).click(); return true; })()`;

const jsClicaAba = (re) => `(() => { ${JS_BASE}
  const a = [...document.querySelectorAll('a, button, li, [role=tab], .nav-link')].filter(vis).find((e) => ${re}.test(limpa(e.innerText)) && limpa(e.innerText).length < 40);
  if (!a) return false; (a.tagName === 'LI' && a.querySelector('a') ? a.querySelector('a') : a).click(); return true; })()`;

const JS_CLICA_CERT = `(() => { const vis = (e) => !!(e && (e.offsetWidth || e.offsetHeight));
  const a = [...document.querySelectorAll('a, button, li, [role=tab], .nav-link')].filter(vis).find((e) => /cert\\.?\\s*digital|e-?cpf/i.test(e.innerText || ''));
  if (a) { a.click(); return true; } return false; })()`;

// abre a aba (recebidas/emitidas) e espera a tabela; entra pelo certificado se o SSO pedir
async function _abrirProc(aba, rot, reAba) {
  const url = URL_PROC + aba;
  const alts = [
    `https://sitafe-sso.sefin.ro.gov.br/acesso_externo/acesso_digital?request_url=${encodeURIComponent(url)}&login_template=default`,
    `https://sitafesec-sso-int.sefin.ro.gov.br/acesso_externo/acesso_digital?request_url=${encodeURIComponent(url)}&login_template=default`,
    url,
  ];
  await P.vai(url, 45000);
  const ate = Date.now() + 120000;
  let tent = 0, entrar = 0, cert = 0, abas = 0, ult = '';
  while (Date.now() < ate) {
    const x = await _espera(JS_PROC, 6000, 800);
    if (x) {
      const naAba = new RegExp(`/${aba}`, 'i').test(x.r.url) || reAba.test(x.r.ativa || '');
      if (naAba) return x;
      if (abas < 2 && (await _jsF(jsClicaAba(String(reAba))))) { abas++; P.log(`procurações: clicou em "${rot}"`); await _sleep(2500); continue; }
      P.log(`procurações: não confirmei a aba "${rot}" (${x.r.url} · ativa: ${x.r.ativa || '—'}) — usando a tabela aberta`);
      return x;
    }
    const u = new URL(P.win().webContents.getURL() || 'about:blank');
    if (P.ehSso(u.host)) {
      const st = await P.js(P.JS_ESTADO_LOGIN).catch(() => null);
      if (st && st.texto !== ult) { P.log(`SSO (procurações): ${st.texto}`); ult = st.texto; }
      if (st && st.captcha) throw new Error('O SSO da SEFIN pediu captcha na entrada e o levantamento parou. Entre uma vez pelo navegador e tente de novo depois.');
      if (st && st.temEntrar && entrar < 3) { await P.js(P.JS_CLICA_ENTRAR); entrar++; P.log('procurações: clicou em Entrar'); await _sleep(3000); continue; }
      if (st && st.temAba && !st.mostraCpf && cert < 2) { await P.js(JS_CLICA_CERT); cert++; P.log('procurações: escolheu a entrada por certificado'); await _sleep(2500); continue; }
      if (abas < 2 && (await _jsF(jsClicaAba(String(reAba))))) { abas++; P.log(`procurações: clicou em "${rot}"`); await _sleep(2500); continue; }
    }
    if (tent < alts.length) { P.log(`procurações: abrindo ${rot} (${tent + 1})`); await P.vai(alts[tent++], 60000); continue; }
    await _sleep(1500);
  }
  await _print(`contador_procuracoes_${aba}.png`);
  throw new Error(`Não consegui abrir a lista de procurações (${rot}) no SSO da SEFIN. Ligue "Mostrar a janela da consulta" no Fisconforme e tente de novo para ver onde parou. `
    + `O print da última tela ficou em "contador_procuracoes_${aba}.png" e o passo a passo em "fisconforme_log.txt", na pasta de dados do FiscoCont+.`);
}

async function _lerAba(aba, rot, reAba) {
  _prog(`Lendo as procurações · ${rot}…`);
  let x = await _abrirProc(aba, rot, reAba);
  P.log(`procurações ${rot}: colunas ${(x.r.hs || []).join(' | ') || '—'}`);
  if (x.r.dt && (await _jsF(JS_PROC_TUDO))) { await _sleep(2500); x = (await _espera(JS_PROC, 15000)) || x; }
  const out = [], vistos = new Set();
  const junta = (r) => { for (const l of r.linhas || []) { if (vistos.has(l.cel)) continue; vistos.add(l.cel); out.push({ ...l, aba }); } };
  junta(x.r);
  if (x.r.max > 1) {
    const base = x.r.url.replace(/([?&])page=\d+&?/, '$1').replace(/[?&]$/, '');
    for (let p = 2; p <= Math.min(x.r.max, 80); p++) {
      _prog(`Lendo as procurações · ${rot} · página ${p} de ${x.r.max}…`);
      await P.vai(`${base}${base.includes('?') ? '&' : '?'}page=${p}`, 45000);
      const y = await _espera(JS_PROC, 20000);
      if (!y) { P.log(`procurações ${rot}: a página ${p} não abriu`); break; }
      junta(y.r);
    }
  } else {
    let assin = x.r.assin, pg = 1;
    while (x.r.temProx && pg < 80) {
      if (!(await _jsF(JS_PROC_PROX))) break;
      await _sleep(1800);
      const y = await _espera(JS_PROC, 15000);
      if (!y || y.r.assin === assin) break;
      pg++; _prog(`Lendo as procurações · ${rot} · página ${pg}…`);
      junta(y.r); assin = y.r.assin; x = y;
    }
  }
  if (out[0]) P.log(`procurações ${rot}: ${out.length} linha(s) · 1ª: ${out[0].cel}`);
  else P.log(`procurações ${rot}: nenhuma linha`);
  return out;
}

// procuração vale? status "Válida", sem revogação/renúncia e expiração indeterminada ou ainda no prazo
function _avalia(p) {
  const st = _N(p.status);
  const dt = (s) => { const m = String(s || '').match(/(\d{2})\/(\d{2})\/(\d{4})/); return m ? new Date(+m[3], +m[2] - 1, +m[1], 23, 59, 59) : null; };
  if (/\d/.test(p.rev)) return { valida: false, motivo: `revogada em ${p.rev}` };
  if (/\d/.test(p.ren)) return { valida: false, motivo: `renunciada em ${p.ren}` };
  if (!/^VALIDA/.test(st)) return { valida: false, motivo: p.status ? `status ${p.status}` : 'sem status' };
  const e = dt(p.exp);
  if (e && e < new Date()) return { valida: false, motivo: `vencida em ${p.exp}` };
  return { valida: true, motivo: '' };
}

// cruza a lista de clientes com as procurações. Empresa: CNPJ completo (cada filial com o seu), depois IE.
// Pessoa física: IE, depois CPF. Outros documentos (CEI/CAEPF): só a IE.
function _cruzar(clientes, procs) {
  const idx = new Map();
  const poe = (k, p) => { if (!k) return; if (!idx.has(k)) idx.set(k, []); idx.get(k).push(p); };
  const usadas = new Set();
  procs.forEach((p, i) => {
    const a = _avalia(p); p._i = i; p.valida = a.valida; p.motivo = a.motivo;
    const cnpj = _so(p.cnpj), cpf = _so(p.cpf), ie = _ie0(p.ie);
    if (cnpj.length === 14) poe(`J${cnpj}`, p);
    if (cpf.length === 11) poe(`F${cpf}`, p);
    if (ie) poe(`I${ie}`, p);
  });
  const res = clientes.map((c) => {
    const d = _so(c.d), ie = _ie0(c.ie);
    const chaves = d.length === 14 ? [[`J${d}`, 'CNPJ'], [`I${ie}`, 'IE']] : d.length === 11 ? [[`I${ie}`, 'IE'], [`F${d}`, 'CPF']] : [[`I${ie}`, 'IE']];
    let achou = null, por = '';
    for (const [k, rot] of chaves) {
      if (!ie && k === 'I') continue;
      const l = idx.get(k) || [];
      const v = l.find((p) => p.valida) || null;
      if (v) { achou = v; por = rot; break; }
      if (!achou && l.length) { achou = l[0]; por = rot; }
    }
    if (achou) usadas.add(achou._i);
    if (achou && achou.valida) for (const [k] of chaves) (idx.get(k) || []).forEach((p) => usadas.add(p._i));
    return achou ? { sit: achou.valida ? 'valida' : 'invalida', aba: achou.aba, status: achou.status, exp: achou.exp, motivo: achou.motivo, por }
      : { sit: 'sem', motivo: 'nenhuma procuração encontrada' };
  });
  const sobra = procs.filter((p) => p.valida && !usadas.has(p._i));
  return { res, sobra };
}

// ------------------------------------------------------------------ lista de clientes (planilha do Admin, guardada só na nuvem)
async function importarClientes(caminho) {
  _exige();
  const { lerXlsx } = require('./xlsx_ler');
  const L = lerXlsx(caminho);
  const iCab = L.findIndex((l) => l.some((c) => /^nome/i.test(c.t.trim())) && l.some((c) => /cnpj|cpf/i.test(c.t)));
  if (iCab < 0) throw new Error('Não achei o cabeçalho na planilha (precisa das colunas Nome, CNPJ e Inscrição estadual).');
  const cab = L[iCab].map((c) => _N(c.t));
  const col = (re) => cab.findIndex((h) => re.test(h));
  const cN = col(/^NOME|RAZAO/), cD = col(/CNPJ|CPF/), cI = col(/INSCRICAO ESTADUAL|^IE$|^I\.E\.?$/), cR = col(/REGIME/);
  if (cN < 0 || cD < 0 || cI < 0) throw new Error('A planilha precisa das colunas Nome, CNPJ e Inscrição estadual.');
  const doc = (c) => { let d = _so(c && c.t); if (c && c.num) { if (d.length === 13) d = `0${d}`; else if (d.length === 10) d = `0${d}`; } return d; };
  const lista = [];
  for (const l of L.slice(iCab + 1)) {
    const n = String((l[cN] || {}).t || '').trim();
    const d = doc(l[cD]);
    if (!n && !d) continue;
    lista.push({ n, d, ie: _so((l[cI] || {}).t), r: cR >= 0 ? String((l[cR] || {}).t || '').trim() : '' });
  }
  if (!lista.length) throw new Error('A planilha não tem clientes.');
  const { db, f } = _fs();
  const ses = auth.sessao() || {};
  const reg = { arquivo: path.basename(caminho), em: new Date().toISOString(), por: ses.nome || ses.email || '', total: lista.length, lista };
  await f.setDoc(f.doc(db, COL, '_clientes'), reg, { merge: false });
  return { ok: true, total: lista.length, arquivo: reg.arquivo };
}
async function _clientes() {
  const { db, f } = _fs();
  const s = await f.getDoc(f.doc(db, COL, '_clientes'));
  return s.exists() ? s.data() : null;
}

// ------------------------------------------------------------------ entrada no portal
async function _entrar(jaLogado) {
  P.canal(CANAL);
  if (!jaLogado) {
    _prog('Entrando no portal da SEFIN com o certificado do contador…');
    await P.loginSso();
    await P.janela();
  }
  _prog('Abrindo a Alteração de contador…');
  await P.vai(URL_ALT, 45000);
  const ate = Date.now() + 100000;
  let ssoTent = 0, cliques = 0, voltas = 0, ult = '';
  while (Date.now() < ate) {
    const f = await _jsF(JS_LISTA);
    if (f) { P.log(`alteração de contador aberta: ${f.r.ies.length} inscrição(ões) na lista`); return f.r.ies; }
    const u = new URL(P.win().webContents.getURL() || 'about:blank');
    if (P.ehSso(u.host)) {
      const st = await P.js(P.JS_ESTADO_LOGIN).catch(() => null);
      if (st && st.texto !== ult) { P.log(`SSO (portal): ${st.texto}`); ult = st.texto; }
      if (st && st.captcha) throw new Error('O portal pediu captcha na entrada e o levantamento parou. Entre uma vez pelo navegador e tente de novo depois.');
      if (st && st.temEntrar && cliques < 3) { await P.js(P.JS_CLICA_ENTRAR); cliques++; P.log('clicou em Entrar'); await _sleep(3000); continue; }
      if (ssoTent < SSO_PORTAL.length && !(st && st.mostraCpf)) { P.log(`tentando a entrada por certificado (${ssoTent + 1})`); await P.vai(SSO_PORTAL[ssoTent++], 60000); continue; }
    } else if (HOST_PORTAL.test(u.host) && !/alteracaocontador/i.test(u.pathname) && voltas < 4) {
      voltas++; await _sleep(1500); await P.vai(URL_ALT, 45000); continue;
    }
    await _sleep(1500);
  }
  await _print('contador_login.png');
  throw new Error('Não consegui abrir a Alteração de contador no Portal do Contribuinte. Ligue "Mostrar a janela da consulta" no Fisconforme e tente de novo para ver onde parou. '
    + 'O print da última tela e o passo a passo ficaram em "contador_login.png" e "fisconforme_log.txt", na pasta de dados do FiscoCont+.');
}

// abre o formulário de uma inscrição e devolve o que está nas Informações Fiscais
async function _abrirForm(ie) {
  let f = await _jsF(JS_LISTA);
  if (!f) { await P.vai(URL_ALT, 45000); f = await _espera(JS_LISTA, 30000); }
  if (!f) throw new Error('a lista de inscrições não abriu');
  const op = f.r.ies.find((x) => x.t.startsWith(ie)) || f.r.ies.find((x) => _mesmaIE(x.t.split('-')[0], ie));
  if (!op) throw new Error('a inscrição não está na lista do contador');
  const r = await _noFrame(f.fr, jsAbrir(op.v));
  if (r && r.erro) throw new Error(r.erro);
  await _sleep(1200);
  const res = await _espera(JS_FORM, 30000, 800);
  if (!res) { await _print('contador_form.png'); throw new Error('o formulário de alteração de contador não abriu'); }
  if (res.r.ie && !_mesmaIE(res.r.ie, ie)) throw new Error(`o portal abriu outra inscrição (${res.r.ie})`);
  if (!res.r.achouCont) { await _print('contador_form.png'); throw new Error('não achei o campo CNPJ/CPF do Contador no formulário'); }
  return res;
}

function _situacao(form, cpf) {
  const c = _so(form.contador);
  if (!c) return 'sem';
  return cpf && c === cpf ? 'nosso' : 'outro';
}

// ------------------------------------------------------------------ levantamento (só leitura): procurações → contador
async function ler() {
  _exige();
  const ct = contador();
  if (!ct.cpf) throw new Error('Escolha o certificado (e-CPF) do contador no módulo Fisconforme antes do levantamento.');
  const cli = await _clientes();
  if (!cli || !Array.isArray(cli.lista) || !cli.lista.length) throw new Error('Carregue a lista de clientes (planilha) antes do levantamento.');
  P.ocupar(); P.limpaLog();
  const inicio = Date.now(), lid = new Date().toISOString();
  const { db, f } = _fs();
  const ses = auth.sessao() || {};
  try {
    // 1) procurações ativas no SSO (as duas abas)
    P.canal(CANAL);
    _prog('Entrando no SSO da SEFIN com o certificado do contador…');
    await P.loginSso();
    await P.janela();
    const procs = [];
    for (const [aba, rot, re] of ABAS_PROC) procs.push(...await _lerAba(aba, rot, re));
    if (!procs.length) {
      await _print('contador_procuracoes.png');
      throw new Error('Não encontrei nenhuma procuração no SSO da SEFIN (Proc. Recebidas e Proc. Emitidas). Nada foi alterado. '
        + 'O print da tela ficou em "contador_procuracoes.png", na pasta de dados do FiscoCont+.');
    }
    const { res, sobra } = _cruzar(cli.lista, procs);
    const validas = procs.filter((p) => p.valida);
    await f.setDoc(f.doc(db, COL, '_procuracoes'), {
      lidoEm: lid, por: ses.nome || ses.email || '', total: procs.length, validas: validas.length,
      recebidas: validas.filter((p) => p.aba === 'recebidas').length, emitidas: validas.filter((p) => p.aba === 'emitidas').length,
      porCliente: res, sobra: sobra.map((p) => ({ nome: p.nome, cnpj: _so(p.cnpj), cpf: _so(p.cpf), ie: _so(p.ie), aba: p.aba, exp: p.exp })),
    }, { merge: false });
    P.log(`procurações: ${procs.length} lida(s), ${validas.length} válida(s) · clientes com procuração válida: ${res.filter((r) => r.sit === 'valida').length} de ${res.length}`);

    // 2) contador: só quem tem procuração válida e IE
    const alvo = [], vistos = new Set();
    cli.lista.forEach((c, i) => { const k = _ie0(c.ie); if (res[i].sit === 'valida' && k && !vistos.has(k)) { vistos.add(k); alvo.push({ ie: _so(c.ie), nome: c.n }); } });
    const cont = { sem: 0, nosso: 0, outro: 0, erro: 0, fora: 0 };
    if (alvo.length) {
      const ies = await _entrar(true);
      for (let i = 0; i < alvo.length; i++) {
        const { nome } = alvo[i];
        const op = ies.find((x) => _mesmaIE((x.t.match(/^(\d{8,14})/) || [])[1], alvo[i].ie));
        const ie = op ? (op.t.match(/^(\d{8,14})/) || [])[1] : alvo[i].ie;
        _prog(`Contador · ${i + 1} de ${alvo.length} · ${nome}`, { i: i + 1, n: alvo.length });
        let doc;
        if (!op) {
          cont.fora++;
          doc = { ie, nome, situacao: 'fora', lidoEm: lid, erro: 'a inscrição não aparece na Alteração de contador do certificado' };
          P.log(`${ie} ${nome}: não aparece na Alteração de contador`);
        } else {
          try {
            let r2;
            try { r2 = await _abrirForm(ie); } catch (e1) { P.log(`${ie}: ${e1.message} · tentando de novo`); await P.vai(URL_ALT, 45000); r2 = await _abrirForm(ie); }
            const sit = _situacao(r2.r, ct.cpf);
            cont[sit]++;
            doc = { ie, nome, razao: r2.r.razao || nome, cnpj: _so(r2.r.cnpj), data: r2.r.data, contador: _so(r2.r.contador), situacao: sit,
              bloqueado: !!r2.r.bloqueado, lidoEm: lid, erro: '' };
            P.log(`${ie} ${nome}: ${sit} (${r2.r.data || 'sem data'} · ${r2.r.contador ? 'contador informado' : 'sem contador'})`);
          } catch (e) {
            cont.erro++; P.log(`${ie} ${nome}: ${e.message || e}`);
            doc = { ie, nome, situacao: 'erro', lidoEm: lid, erro: String(e.message || e).slice(0, 200) };
          }
          await P.vai(URL_ALT, 45000);
        }
        await f.setDoc(f.doc(db, COL, ie), doc, { merge: true });
        try { D.notificar('contador:empresa', { i: i + 1, n: alvo.length }); } catch (_) {}
      }
    }
    const meta = { ultimaLeitura: lid, por: ses.nome || ses.email || '', empresas: alvo.length, ...cont, duracaoSeg: Math.round((Date.now() - inicio) / 1000),
      ies: alvo.map((x) => _ie0(x.ie)) };
    await f.setDoc(f.doc(db, COL, '_meta'), meta, { merge: false });
    _prog('', { fim: true });
    return { ok: true, ...meta };
  } catch (e) {
    P.log(`contador: parou · ${e.message || e}`); _prog('', { fim: true });
    throw e;
  } finally { P.liberar(true); }
}

// uma linha por cliente da planilha: procuração + o que foi lido na Alteração de contador
async function dados() {
  _exige();
  const { db, f } = _fs();
  const snap = await f.getDocs(f.collection(db, COL));
  let meta = null, cli = null, pr = null; const porIe = new Map();
  snap.forEach((d) => {
    if (d.id === '_meta') meta = d.data(); else if (d.id === '_clientes') cli = d.data(); else if (d.id === '_procuracoes') pr = d.data();
    else if (!ESPECIAIS.has(d.id)) { const x = d.data(); porIe.set(_ie0(x.ie || d.id), x); }
  });
  const alvo = meta && Array.isArray(meta.ies) ? new Set(meta.ies) : new Set();
  const lista = ((cli && cli.lista) || []).map((c, i) => {
    const proc = pr && pr.porCliente && pr.porCliente.length === cli.lista.length ? pr.porCliente[i] : null;
    const k = _ie0(c.ie);
    const lido = k && alvo.has(k) ? porIe.get(k) || null : null;
    let situacao;
    if (!k) situacao = 'sem_ie';
    else if (!proc) situacao = 'pendente';
    else if (proc.sit !== 'valida') situacao = 'sem_proc';
    else situacao = lido ? lido.situacao : 'pendente';
    return { nome: c.n, doc: c.d, ie: c.ie, ieLida: lido ? lido.ie : '', regime: c.r, proc, situacao,
      data: lido ? lido.data || '' : '', contador: lido ? lido.contador || '' : '', erro: lido ? lido.erro || '' : '', cadastro: lido ? lido.cadastro || null : null };
  });
  const ct = contador();
  return {
    meta, lista,
    clientes: cli ? { arquivo: cli.arquivo, em: cli.em, por: cli.por, total: cli.total } : null,
    procuracoes: pr ? { lidoEm: pr.lidoEm, total: pr.total, validas: pr.validas, recebidas: pr.recebidas, emitidas: pr.emitidas, sobra: pr.sobra || [],
      desatualizada: !!(cli && pr.porCliente && pr.porCliente.length !== cli.lista.length) || !!(cli && pr.lidoEm < cli.em) } : null,
    contador: { nome: ct.nome, mascara: ct.mascara, ok: !!ct.cpf },
  };
}

// ------------------------------------------------------------------ cadastrar o contador (só onde está vazio e com procuração válida)
async function cadastrar({ ies, dataInicio }) {
  _exige();
  const ct = contador();
  if (!ct.cpf) throw new Error('Escolha o certificado (e-CPF) do contador no módulo Fisconforme.');
  const data = String(dataInicio || '01/01/2026').trim();
  if (!/^\d{2}\/\d{2}\/\d{4}$/.test(data)) throw new Error('Data de início inválida (use DD/MM/AAAA).');
  const lista = [...new Set((ies || []).map(_so).filter(Boolean))];
  if (!lista.length) throw new Error('Nenhuma empresa escolhida.');
  const { db, f } = _fs();
  const ms = await f.getDoc(f.doc(db, COL, '_meta'));
  const permitidas = new Set(ms.exists() && Array.isArray(ms.data().ies) ? ms.data().ies : []);
  P.ocupar(); P.limpaLog();
  const ses = auth.sessao() || {};
  const out = [];
  try {
    await _entrar();
    for (let i = 0; i < lista.length; i++) {
      const ie = lista[i];
      _prog(`Cadastrando ${i + 1} de ${lista.length} · IE ${ie}`, { i: i + 1, n: lista.length });
      const reg = { ie, ok: false, msg: '' };
      if (!permitidas.has(_ie0(ie))) {
        reg.msg = 'sem procuração válida no último levantamento — nada foi alterado';
        out.push(reg); continue;
      }
      try {
        const res = await _abrirForm(ie);
        if (_so(res.r.contador)) {
          reg.msg = 'a empresa já tem contador informado — nada foi alterado';
        } else {
          const s = await _noFrame(res.fr, jsPreparar(data));
          if (s && s.erro) throw new Error(s.erro);
          const wc = P.win().webContents;
          wc.focus();
          // data de início (só quando está vazia): digitada como uma pessoa
          if (s.foco === 'data') {
            await _noFrame(res.fr, jsFoca('data'));
            await wc.insertText(data);
            await _sleep(300);
            const d1 = await _noFrame(res.fr, jsSair('data'));
            P.log(`${ie}: data de início digitada → ${(d1 && d1.v) || '(vazio)'}`);
            await _sleep(800);
          }
          // CPF do contador: digitado e depois sai do campo (o portal busca o contador nesse momento)
          await _noFrame(res.fr, jsFoca('cont'));
          await wc.insertText(ct.cpf);
          await _sleep(400);
          // sai do campo com um Tab de verdade (a busca do contador no portal roda nessa saída) e confere depois
          try { wc.sendInputEvent({ type: 'keyDown', keyCode: 'Tab' }); wc.sendInputEvent({ type: 'keyUp', keyCode: 'Tab' }); } catch (_) {}
          await _sleep(500);
          const c1 = await _noFrame(res.fr, jsSair('cont'));
          if (!c1 || _so(c1.v) !== ct.cpf) {
            await _print(`contador_${ie}.png`);
            throw new Error(`o CPF do contador não ficou no campo (ficou "${(c1 && c1.v) || ''}") — nada foi salvo`);
          }
          await _sleep(3500);   // espera a busca do contador no portal
          // um segundo campo "CNPJ/CPF Contabilista" vazio (visível): também recebe o CPF, digitado
          const m2 = await _noFrame(res.fr, JS_MARCA_CONTAB).catch(() => null);
          if (m2 && m2.ok) {
            await _noFrame(res.fr, jsFoca('cont2'));
            await wc.insertText(ct.cpf);
            try { wc.sendInputEvent({ type: 'keyDown', keyCode: 'Tab' }); wc.sendInputEvent({ type: 'keyUp', keyCode: 'Tab' }); } catch (_) {}
            const c2 = await _noFrame(res.fr, jsSair('cont2'));
            P.log(`${ie}: campo "Contabilista" (${m2.nome || 'sem nome'}) também recebeu o CPF → ${(c2 && c2.v) || '(vazio)'}`);
            await _sleep(2500);
          }
          const fi = await _noFrame(res.fr, JS_FISCAIS).catch(() => null);
          P.log(`${ie}: antes de salvar · ${((fi && fi.campos) || []).join(' | ') || 'sem campos lidos'}`);
          const cc = await _noFrame(res.fr, JS_CAMPOS_CONT).catch(() => null);
          const resumo = ((cc && cc.campos) || []).map((x) => `${x.rot || x.nome || '?'} [${x.tipo}${x.vis ? '' : ', oculto'}${x.so ? ', só leitura' : ''}${x.marca ? ', ' + x.marca : ''}] = ${x.v ? (_so(x.v) === ct.cpf ? 'CPF do contador' : _so(x.v).length >= 11 ? `(número com ${_so(x.v).length} dígitos)` : x.v.slice(0, 40)) : '(vazio)'}`);
          P.log(`${ie}: campos do contador antes de salvar · ${resumo.join(' | ') || 'nenhum achado'}`);
          const sv = await _noFrame(res.fr, jsClicaSalvar());
          if (sv && sv.erro) throw new Error(sv.erro);
          await _sleep(3000);
          const pos = await _jsF(JS_POS);
          const msgs = (pos && pos.r.msgs) || [];
          P.log(`${ie}: salvar → ${msgs.join(' | ') || 'sem mensagem'}`);
          // confere: abre a empresa de novo e lê o que ficou gravado
          await P.vai(URL_ALT, 45000);
          const ver = await _abrirForm(ie);
          const gravou = _so(ver.r.contador) === ct.cpf;
          reg.ok = gravou;
          reg.data = ver.r.data;
          reg.msg = gravou ? `cadastrado · data de início ${ver.r.data || data}` : `o portal não gravou${msgs.length ? `: ${msgs.join(' · ')}` : ''}`;
          if (!gravou) { await _print(`contador_${ie}.png`); if (resumo.length) reg.msg += ` · campos do contador antes de salvar: ${resumo.join(' | ')}`.slice(0, 600); }
          await f.setDoc(f.doc(db, COL, ie), {
            ie, data: ver.r.data, contador: _so(ver.r.contador), situacao: _situacao(ver.r, ct.cpf), lidoEm: new Date().toISOString(), erro: '',
            cadastro: { em: new Date().toISOString(), por: ses.nome || ses.email || '', ok: gravou, msg: reg.msg },
          }, { merge: true });
        }
      } catch (e) {
        reg.msg = String(e.message || e).slice(0, 200);
        P.log(`${ie}: cadastro parou · ${reg.msg}`);
        await f.setDoc(f.doc(db, COL, ie), { cadastro: { em: new Date().toISOString(), por: ses.nome || ses.email || '', ok: false, msg: reg.msg } }, { merge: true });
      }
      out.push(reg);
      try { D.notificar('contador:empresa', { i: i + 1, n: lista.length }); } catch (_) {}
      await P.vai(URL_ALT, 45000);
    }
    _prog('', { fim: true });
    return { ok: true, resultado: out, cadastrados: out.filter((x) => x.ok).length };
  } catch (e) {
    P.log(`contador: cadastro parou · ${e.message || e}`); _prog('', { fim: true });
    throw e;
  } finally { P.liberar(true); }
}

module.exports = { init, ler, dados, cadastrar, importarClientes, contador: () => { _exige(); const c = contador(); return { nome: c.nome, mascara: c.mascara, ok: !!c.cpf } },
  _t: { JS_CAMPOS_CONT, JS_MARCA_CONTAB, JS_PROC, JS_PROC_TUDO, JS_PROC_PROX, jsClicaAba, _avalia, _cruzar, jsPreparar, jsFoca, jsSair, JS_FISCAIS, jsClicaSalvar, JS_POS, JS_FORM } };
