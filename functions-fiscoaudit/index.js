'use strict';
// Servidor do FiscoAudit PRO+ (Cloud Functions, mesmo projeto Firebase do FiscoCont+, codebase "fiscoaudit").
//   • usa os usuários que já existem em usuarios/{uid}: só leitura, nada do FiscoCont+ é alterado;
//   • a chave da Anthropic é a que já está em config/chat_ia e só o servidor lê;
//   • fiscoaudit/config guarda o limite mensal e quem está liberado; fiscoaudit_uso/{AAAA-MM} guarda o gasto do mês.
// Nenhuma dessas coleções tem regra no Firestore: os computadores não leem nem gravam nelas, só estas funções.
const { onCall, HttpsError } = require('firebase-functions/v2/https');
const { initializeApp } = require('firebase-admin/app');
const { getFirestore, FieldValue } = require('firebase-admin/firestore');
const ia = require('./ia');

initializeApp();
const db = getFirestore();
const OP = { region: 'southamerica-east1', maxInstances: 5, concurrency: 20 };
const LIMITE_PADRAO = 50;           // US$ por mês, até o Admin escolher outro valor
const RESERVA = { ncm: 0.4, icms: 0.8, novidades: 1.2 };

async function quem(req, soAdmin) {
  const a = req.auth;
  if (!a || a.token?.firebase?.sign_in_provider !== 'password') throw new HttpsError('unauthenticated', 'Entre com o seu usuário para continuar.');
  const s = await db.doc(`usuarios/${a.uid}`).get();
  const c = s.exists ? s.data() : null;
  if (!c || c.ativo !== true || c.descontinuado === true) throw new HttpsError('permission-denied', 'Usuário sem acesso.');
  if (c.trocarSenha === true) throw new HttpsError('permission-denied', 'Crie a sua senha antes de continuar.');
  if (soAdmin && c.perfil !== 'admin') throw new HttpsError('permission-denied', 'Só o Admin pode fazer isso.');
  return { uid: a.uid, nome: c.nome || a.token.email || '', perfil: c.perfil };
}
const mes = () => new Intl.DateTimeFormat('en-CA', { timeZone: 'America/Porto_Velho', year: 'numeric', month: '2-digit' }).format(new Date()).slice(0, 7);
async function config() { const s = await db.doc('fiscoaudit/config').get(); const d = s.exists ? s.data() : {}; return { limite: typeof d.limiteUsd === 'number' ? d.limiteUsd : LIMITE_PADRAO, pessoas: d.pessoas || {} }; }
// Admin sempre entra; perfil Fiscal entra por padrão; os demais, só se o Admin liberar. O Admin pode desligar qualquer pessoa.
const liberado = (u, cfg) => u.perfil === 'admin' || (typeof cfg.pessoas[u.uid] === 'boolean' ? cfg.pessoas[u.uid] : u.perfil === 'fiscal');

exports.fiscoauditEstado = onCall({ ...OP, memory: '256MiB' }, async (req) => {
  const u = await quem(req), cfg = await config();
  const uso = (await db.doc(`fiscoaudit_uso/${mes()}`).get()).data() || {};
  return { liberado: liberado(u, cfg), admin: u.perfil === 'admin', limite: cfg.limite, gasto: Math.max(0, uso.total || 0), modelo: ia.MODELO };
});

exports.fiscoauditAdmin = onCall({ ...OP, memory: '256MiB' }, async (req) => {
  await quem(req, true);
  const d = req.data || {}, ref = db.doc('fiscoaudit/config');
  if (d.acao === 'limite') {
    const v = Number(d.valor);
    if (!(v >= 0 && v <= 5000)) throw new HttpsError('invalid-argument', 'Informe um limite entre 0 e 5.000 dólares.');
    await ref.set({ limiteUsd: v }, { merge: true });
  } else if (d.acao === 'liberar') {
    if (!/^[\w-]{5,128}$/.test(d.uid || '')) throw new HttpsError('invalid-argument', 'Usuário inválido.');
    await ref.set({ pessoas: { [d.uid]: d.on === true } }, { merge: true });
  } else if (d.acao !== 'ver') throw new HttpsError('invalid-argument', 'Ação desconhecida.');
  const cfg = await config(), uso = (await db.doc(`fiscoaudit_uso/${mes()}`).get()).data() || {};
  const us = await db.collection('usuarios').get();
  return { limite: cfg.limite, gasto: Math.max(0, uso.total || 0), mes: mes(), pessoas: us.docs.map((x) => ({ uid: x.id, ...x.data() })).filter((x) => x.ativo === true && x.descontinuado !== true)
    .map((x) => ({ uid: x.uid, nome: x.nome || x.email, perfil: x.perfil, liberado: liberado(x, cfg), gasto: Math.max(0, (uso.pessoas || {})[x.uid] || 0) })).sort((a, b) => String(a.nome).localeCompare(b.nome)) };
});

exports.fiscoauditIA = onCall({ ...OP, timeoutSeconds: 900, memory: '512MiB' }, async (req) => {
  const u = await quem(req), cfg = await config();
  if (!liberado(u, cfg)) throw new HttpsError('permission-denied', 'O FiscoAudit PRO+ não está liberado para você. Fale com o Admin.');
  const tarefa = String(req.data?.tarefa || '');
  let corpo;
  try { corpo = ia.montar(tarefa, req.data || {}); } catch (e) { throw new HttpsError('invalid-argument', e.message); }
  const k = await db.doc('config/chat_ia').get();
  const chave = k.exists ? k.data().anthropic_key : null;
  if (!chave) throw new HttpsError('failed-precondition', 'A chave da IA não está configurada no servidor.');
  // Reserva antes de gastar: vários lotes ao mesmo tempo não passam do limite do mês.
  const uso = db.doc(`fiscoaudit_uso/${mes()}`), r = RESERVA[tarefa];
  await db.runTransaction(async (t) => {
    const g = ((await t.get(uso)).data() || {}).total || 0;
    if (g + r > cfg.limite) throw new HttpsError('resource-exhausted', `O limite de IA do mês (US$ ${cfg.limite.toFixed(2)}) foi atingido. O Admin pode aumentar em Configurações.`);
    t.set(uso, { total: FieldValue.increment(r) }, { merge: true });
  });
  let gasto = 0;
  try {
    const x = await ia.chamar(corpo, chave, async (v) => { gasto += v; });
    return { resposta: x.json, usd: x.usd, buscas: x.buscas };
  } catch (e) {
    console.error('fiscoauditIA', tarefa, e.message);
    throw new HttpsError('internal', e.publico ? e.message : 'Falha ao falar com a IA. Tente de novo.');
  } finally {
    await uso.set({ total: FieldValue.increment(gasto - r), pessoas: { [u.uid]: FieldValue.increment(gasto) }, atualizado: FieldValue.serverTimestamp() }, { merge: true }).catch((e) => console.error('uso', e.message));
  }
});
