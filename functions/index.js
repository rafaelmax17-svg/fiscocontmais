'use strict';
// Funções do FiscoCont+ no servidor do Google (Cloud Functions, 2ª geração, região São Paulo).
//
// Aqui fica o que NÃO pode ficar nos computadores do escritório:
//   • a credencial de administrador do Firebase (a função já roda com ela — nenhuma máquina precisa dela);
//   • a chave da API da Anthropic (lida do Firestore config/chat_ia, que nenhum computador consegue mais ler).
// Toda função confere quem chamou: login individual (e-mail e senha) e cadastro ativo em usuarios/{uid}; as de
// administração exigem perfil Admin.

const { onCall, HttpsError } = require('firebase-functions/v2/https');
const { setGlobalOptions } = require('firebase-functions/v2');
const { initializeApp } = require('firebase-admin/app');
const { getFirestore, FieldValue } = require('firebase-admin/firestore');
const { getAuth } = require('firebase-admin/auth');
const crypto = require('crypto');
const { SISTEMA_CHAT_IA } = require('./chatPrompt');

initializeApp();
setGlobalOptions({ region: 'southamerica-east1', maxInstances: 5 });

const db = getFirestore();
const PERFIS = ['fiscal', 'contabil', 'admin'];
const ADMIN_PRINCIPAL = 'rafael.max17@gmail.com';     // dono do sistema: ninguém altera perfil, situação ou senha dele

async function quemChamou(req, exigirAdmin) {
  const a = req.auth;
  if (!a || !a.token || a.token.firebase?.sign_in_provider !== 'password') {
    throw new HttpsError('unauthenticated', 'Entre com o seu usuário para continuar.');
  }
  const snap = await db.doc(`usuarios/${a.uid}`).get();
  const cad = snap.exists ? snap.data() : null;
  if (!cad || cad.ativo !== true) throw new HttpsError('permission-denied', 'Usuário sem acesso.');
  if (cad.trocarSenha === true) throw new HttpsError('permission-denied', 'Crie a sua senha antes de continuar: atualize o FiscoCont+ e entre de novo.');
  if (exigirAdmin && cad.perfil !== 'admin') throw new HttpsError('permission-denied', 'Acesso restrito ao Admin.');
  return { uid: a.uid, email: (a.token.email || '').toLowerCase(), ...cad };
}

// Senha provisória legível: 3 blocos (sem letras/números que se confundem: 0/O, 1/l/I).
function senhaProvisoria() {
  const L = 'ABCDEFGHJKMNPQRSTUVWXYZ', l = 'abcdefghjkmnpqrstuvwxyz', N = '23456789';
  const pega = (s, n) => Array.from({ length: n }, () => s[crypto.randomInt(s.length)]).join('');
  return `${pega(L, 1)}${pega(l, 2)}${pega(N, 1)}-${pega(L, 1)}${pega(l, 1)}${pega(N, 2)}-${pega(l, 2)}${pega(N, 1)}`;
}

function modulosValidos(m) {
  if (m === undefined || m === null) return null;
  if (!Array.isArray(m) || m.length > 200) throw new HttpsError('invalid-argument', 'Lista de módulos inválida.');
  return [...new Set(m.filter((x) => typeof x === 'string' && /^[a-z0-9-]{2,40}$/.test(x)))];
}

// ------------------------------------------------------------------ cadastro de usuário (Admin)
exports.criarUsuario = onCall(async (req) => {
  const adm = await quemChamou(req, true);
  const email = String(req.data?.email || '').trim().toLowerCase();
  const nome = String(req.data?.nome || '').trim();
  const perfil = String(req.data?.perfil || '');
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) throw new HttpsError('invalid-argument', 'E-mail inválido.');
  if (!nome) throw new HttpsError('invalid-argument', 'Informe o nome.');
  if (!PERFIS.includes(perfil)) throw new HttpsError('invalid-argument', 'Perfil inválido.');
  const modulos = modulosValidos(req.data?.modulos);
  const senha = senhaProvisoria();
  let user;
  try {
    user = await getAuth().createUser({ email, password: senha, displayName: nome, emailVerified: true });
  } catch (e) {
    if (e.code === 'auth/email-already-exists') {
      user = await getAuth().getUserByEmail(email);
      const ja = await db.doc(`usuarios/${user.uid}`).get();
      if (ja.exists) throw new HttpsError('already-exists', 'Esse e-mail já está cadastrado. Use "Gerar nova senha" na lista.');
      await getAuth().updateUser(user.uid, { password: senha, displayName: nome, disabled: false });
    } else {
      throw new HttpsError('internal', 'Não foi possível criar o usuário: ' + e.message);
    }
  }
  await db.doc(`usuarios/${user.uid}`).set({
    nome, email, perfil, ativo: true, trocarSenha: true, ...(modulos ? { modulos } : {}),
    criadoEm: FieldValue.serverTimestamp(), criadoPor: adm.email,
  });
  await db.doc(`convites/${email}`).delete().catch(() => {});
  return { uid: user.uid, senha };
});

// ------------------------------------------------------------------ nova senha provisória (Admin)
exports.novaSenhaProvisoria = onCall(async (req) => {
  const adm = await quemChamou(req, true);
  const uid = String(req.data?.uid || '');
  const ref = db.doc(`usuarios/${uid}`);
  const snap = await ref.get();
  if (!uid || !snap.exists) throw new HttpsError('not-found', 'Usuário não encontrado.');
  if (String(snap.data().email || '').toLowerCase() === ADMIN_PRINCIPAL)
    throw new HttpsError('permission-denied', 'A senha do Admin principal não pode ser trocada por aqui.');
  const senha = senhaProvisoria();
  await getAuth().updateUser(uid, { password: senha });
  await getAuth().revokeRefreshTokens(uid);          // derruba sessões abertas com a senha antiga
  await ref.update({ trocarSenha: true, alteradoEm: FieldValue.serverTimestamp(), alteradoPor: adm.email });
  return { senha };
});

// ------------------------------------------------------------------ chat de ajuda tributária
exports.chatIA = onCall({ timeoutSeconds: 120, memory: '256MiB' }, async (req) => {
  await quemChamou(req, false);
  const mensagem = String(req.data?.mensagem || '').slice(0, 8000);
  const historico = Array.isArray(req.data?.historico) ? req.data.historico.slice(-30) : [];
  if (!mensagem.trim()) throw new HttpsError('invalid-argument', 'Mensagem vazia.');
  const cfg = await db.doc('config/chat_ia').get();
  const chave = cfg.exists ? cfg.data().anthropic_key : null;
  if (!chave) throw new HttpsError('failed-precondition', 'Chave de IA ainda não configurada na nuvem (config/chat_ia).');
  const resp = await fetch('https://api.anthropic.com/v1/messages', {
    method: 'POST',
    headers: { 'x-api-key': chave, 'anthropic-version': '2023-06-01', 'content-type': 'application/json' },
    body: JSON.stringify({
      model: 'claude-sonnet-4-6', max_tokens: 1500, system: SISTEMA_CHAT_IA,
      messages: [...historico, { role: 'user', content: mensagem }],
      tools: [{ type: 'web_search_20250305', name: 'web_search' }],
    }),
  });
  if (!resp.ok) {
    const t = await resp.text().catch(() => '');
    throw new HttpsError('internal', `Erro na API (${resp.status}): ${t.slice(0, 200)}`);
  }
  const data = await resp.json();
  const texto = (data.content || []).filter((b) => b.type === 'text').map((b) => b.text).join('\n');
  return { texto, resposta: { role: 'assistant', content: data.content } };
});

// ------------------------------------------------------------------ Fisconforme (SEFIN-RO) — explicação da notificação
// Só o Admin. Recebe a malha e, se houver, o texto da notificação JÁ SEM CNPJ, CPF, IE e nome do cliente (o programa
// tira antes de mandar; aqui tiramos de novo por segurança). Cada uso fica registrado em uso_ia.
const SISTEMA_FISCONFORME = `Você explica notificações do FISCONFORME, o programa de autorregularização da Secretaria de Estado de Finanças de Rondônia (SEFIN-RO, Decreto 23.856/2019), para a equipe fiscal de um escritório de contabilidade.

Responda em português, em texto corrido e curto, com estas 4 partes, cada uma começando pelo título em negrito:
**O que a SEFIN encontrou** — em 2 ou 3 frases, o cruzamento que gerou a malha (por exemplo NF-e emitida contra a empresa × EFD ICMS/IPI entregue).
**Causas mais comuns** — 2 a 4 itens curtos, separados por ponto e vírgula, do que costuma provocar isso no escritório (nota não escriturada, nota de outro período, chave errada, nota cancelada/denegada, desconhecimento da operação etc.).
**Como regularizar** — o caminho prático: retificar a EFD (quais registros), recolher a diferença, manifestar o destinatário, ou contestar pelo Processo online com documentos, conforme o caso. Diga que pagar/regularizar dentro do prazo exclui a notificação e afasta a multa moratória (art. 3º, §§ 1º e 2º do Decreto 23.856/2019, benefício 1 vez a cada 6 meses).
**Quando vale contestar** — 1 ou 2 frases.

Regras: não invente valores, artigos ou prazos que não estejam no texto recebido ou na legislação; se o texto da notificação trouxer prazo, valor ou período, destaque-os. Nunca use as palavras "IA", "inteligência artificial" ou "assistente". Sem preâmbulo, sem despedida, sem markdown além do negrito dos títulos.`;

function _anonimiza(t) {
  return String(t || '')
    .replace(/\d{2}\.?\d{3}\.?\d{3}\/?\d{4}-?\d{2}/g, '[CNPJ]')
    .replace(/\d{3}\.?\d{3}\.?\d{3}-?\d{2}/g, '[CPF]')
    .replace(/\b\d{9,14}\b/g, '[IE]')
    .slice(0, 6000);
}

exports.explicarFisconforme = onCall({ timeoutSeconds: 120, memory: '256MiB' }, async (req) => {
  const quem = await quemChamou(req, false);
  // mesmo critério do módulo: Admin, Fiscal (padrão do perfil) ou quem recebeu o Fisconforme nos módulos liberados
  const libera = quem.perfil === 'admin'
    || (Array.isArray(quem.modulos) ? quem.modulos.includes('fiscal-fisconforme') : quem.perfil === 'fiscal');
  if (!libera) throw new HttpsError('permission-denied', 'Sem acesso ao módulo Fisconforme.');
  const malha = String(req.data?.malha || '').slice(0, 200).trim();
  const periodo = String(req.data?.periodo || '').replace(/\D/g, '').slice(0, 6);
  const detalhe = _anonimiza(req.data?.detalhe || '');
  if (!malha) throw new HttpsError('invalid-argument', 'Informe a malha.');
  const cfg = await db.doc('config/chat_ia').get();
  const chave = cfg.exists ? cfg.data().anthropic_key : null;
  if (!chave) throw new HttpsError('failed-precondition', 'Chave ainda não configurada na nuvem (config/chat_ia).');
  const pedido = `Malha do Fisconforme: ${malha}` + (periodo ? `\nPeríodo de referência: ${periodo.slice(4)}/${periodo.slice(0, 4)}` : '')
    + (detalhe ? `\n\nTexto da notificação (dados do contribuinte removidos):\n${detalhe}` : '\n\n(Sem o texto da notificação: explique a malha de forma geral.)');
  const resp = await fetch('https://api.anthropic.com/v1/messages', {
    method: 'POST',
    headers: { 'x-api-key': chave, 'anthropic-version': '2023-06-01', 'content-type': 'application/json' },
    body: JSON.stringify({ model: 'claude-sonnet-4-6', max_tokens: 1100, system: SISTEMA_FISCONFORME,
      messages: [{ role: 'user', content: pedido }] }),
  });
  if (!resp.ok) {
    const t = await resp.text().catch(() => '');
    throw new HttpsError('internal', `Erro ao gerar a explicação (${resp.status}): ${t.slice(0, 200)}`);
  }
  const data = await resp.json();
  const texto = (data.content || []).filter((b) => b.type === 'text').map((b) => b.text).join('\n').trim();
  await db.collection('uso_ia').add({ modulo: 'fisconforme', uid: quem.uid, email: quem.email, malha,
    comDetalhe: !!detalhe, em: FieldValue.serverTimestamp() }).catch(() => {});
  return { texto };
});

// ------------------------------------------------------------------ NCM suspeito no cadastro (só Admin, por enquanto)
// Recebe só descrição do produto + NCM (+ descrição oficial do NCM). Nada de nome, CNPJ ou IE: o computador já manda
// sem isso e aqui ainda tiramos qualquer número longo. Devolve só os itens em que o NCM não combina com a descrição.
const SISTEMA_NCM = `Você é especialista em classificação fiscal de mercadorias pela NCM (Nomenclatura Comum do Mercosul / TIPI).
Recebe uma lista de produtos do cadastro de uma empresa brasileira: id, descrição do produto (d), NCM informado (n) e a descrição oficial desse NCM (nd).
Tarefa: apontar SOMENTE os produtos em que o NCM informado claramente NÃO corresponde ao produto descrito.
Regras:
- Não aponte diferenças pequenas ou discutíveis entre subitens parecidos; aponte quando o NCM é de outro produto (ex.: refrigerante com NCM de cerveja, arroz com NCM de trigo, pneu com NCM de rodas).
- "ncm": o NCM correto com 8 dígitos, só números, quando tiver segurança; se não tiver, deixe "".
- "conf": "alta" quando a descrição deixa claro qual é o produto e o NCM é de outro produto; "media" quando a descrição é genérica, abreviada demais ou pode ser mais de um produto (ex.: kit, diversos).
- "motivo": uma frase curta em português simples, para um analista fiscal, dizendo o que é o produto e por que o NCM não combina. Não cite inteligência artificial.
- Abreviações comuns de supermercado e atacado: REFRIG = refrigerante, CERV = cerveja, T1 = tipo 1, LT = lata, PET = garrafa plástica, CX = caixa, PCT = pacote, UN = unidade.
Responda SOMENTE com JSON válido, sem texto antes ou depois: {"suspeitos":[{"i":0,"ncm":"","conf":"alta","motivo":""}]}. Lista vazia se todos combinam.`;

exports.ncmSuspeito = onCall({ timeoutSeconds: 180, memory: '256MiB' }, async (req) => {
  const quem = await quemChamou(req, true);
  const itens = Array.isArray(req.data?.itens) ? req.data.itens.slice(0, 200) : [];
  if (!itens.length) return { suspeitos: [] };
  const limpo = itens.map((x) => ({
    i: Number(x.i) || 0,
    d: String(x.d || '').replace(/\d{9,}/g, '').slice(0, 120),
    n: String(x.n || '').replace(/\D/g, '').slice(0, 8),
    nd: String(x.nd || '').slice(0, 100),
  }));
  const cfg = await db.doc('config/chat_ia').get();
  const chave = cfg.exists ? cfg.data().anthropic_key : null;
  if (!chave) throw new HttpsError('failed-precondition', 'Chave ainda não configurada na nuvem (config/chat_ia).');
  const resp = await fetch('https://api.anthropic.com/v1/messages', {
    method: 'POST',
    headers: { 'x-api-key': chave, 'anthropic-version': '2023-06-01', 'content-type': 'application/json' },
    body: JSON.stringify({ model: 'claude-sonnet-4-6', max_tokens: 8000, system: SISTEMA_NCM,
      messages: [{ role: 'user', content: JSON.stringify(limpo) }] }),
  });
  if (!resp.ok) {
    const t = await resp.text().catch(() => '');
    throw new HttpsError('internal', `Erro na análise dos NCM (${resp.status}): ${t.slice(0, 200)}`);
  }
  const data = await resp.json();
  const texto = (data.content || []).filter((b) => b.type === 'text').map((b) => b.text).join('\n');
  const j = _jsonDe(texto) || {};
  const ids = new Set(limpo.map((x) => x.i));
  const suspeitos = (Array.isArray(j.suspeitos) ? j.suspeitos : []).filter((s) => s && ids.has(Number(s.i))).map((s) => ({
    i: Number(s.i), ncm: String(s.ncm || '').replace(/\D/g, '').slice(0, 8),
    conf: s.conf === 'alta' ? 'alta' : 'media', motivo: String(s.motivo || '').slice(0, 300),
  }));
  await db.collection('uso_ia').add({ modulo: 'ncm-suspeito', uid: quem.uid, email: quem.email, itens: limpo.length,
    suspeitos: suspeitos.length, em: FieldValue.serverTimestamp() }).catch(() => {});
  return { suspeitos };
});

// ------------------------------------------------------------------ Auditoria Tributária do SPED (equipe do Fiscal)
// NCM de cada produto pela descrição, para a planilha do cliente. Recebe só descrição + NCM (+ descrição oficial do NCM):
// nada de nome, CNPJ, IE, fornecedor ou nota. Limite de auditorias por mês para o escritório, definido pelo Admin
// (config_equipe/auditoria_tributaria). Cada produto já analisado fica guardado (ncm_cache) e não é pago de novo.
const SISTEMA_AUDIT_NCM = `Você é especialista em classificação fiscal de mercadorias pela NCM (Nomenclatura Comum do Mercosul / TIPI), auditando o cadastro de produtos de um comércio brasileiro (supermercado, atacado, loja).
Recebe uma lista: id (i), descrição do produto (d), NCM informado (n, pode vir vazio) e a descrição oficial desse NCM (nd).
Devolva SOMENTE os produtos com problema de NCM ou que precisam de confirmação:
- "ncm": o NCM correto, 8 dígitos, só números. Quando o NCM vier vazio, indique sempre o mais provável pela descrição. Quando não tiver segurança, deixe "" e explique em "confirmar".
- "conf": "alta" quando a descrição deixa claro o produto e o NCM informado é de outro produto ou de outro subitem bem definido (ex.: pão de forma com NCM de pão de especiarias; ovo de galinha com NCM de ovos de outras aves; sacola de polietileno com NCM de outros plásticos); "media" quando a descrição é genérica ou abreviada demais.
- "trocado": true só quando o NCM informado é de um produto de categoria totalmente diferente (ex.: alimento com NCM de xampu, escova de dentes ou sabonete; bala com NCM de embalagem) — sinal de que o item da nota foi lançado no código errado. Nos demais casos, false.
- "motivo": uma frase curta, em português simples, para o cliente: o que é o produto e por que o NCM não serve. Modelos: "Pão de alho; NCM atual é de pão de especiarias." / "Produto alimentício com NCM de xampu." / "Papel-toalha tem NCM próprio.". Não cite inteligência artificial nem a sua análise.
- "confirmar": só quando a descrição não basta para fechar o NCM (material, composição, se é congelado, se é iogurte ou bebida láctea...). Frase curta dizendo o que olhar no rótulo e qual NCM em cada caso. Senão "".
Use somente códigos que existem na NCM vigente (Tabela NCM da Resolução Gecex 272/2021, com as alterações, e TIPI do Decreto 11.158/2022); não invente nem complete códigos: o sistema confere cada código sugerido na tabela oficial e descarta o que não existir. Na dúvida entre dois códigos, não escolha: explique em "confirmar".
Não aponte diferenças discutíveis entre subitens parecidos quando a descrição não permite decidir. Não trate de ICMS, alíquota ou CEST: isso é conferido pelo sistema no RICMS/RO.
Abreviações comuns: REFRIG = refrigerante, CERV = cerveja, BISC = biscoito, IOG = iogurte, CR = creme, COND = condicionador, DESOD = desodorante, ABS = absorvente, ESC = escova, MORT = mortadela, LING = linguiça, T1 = tipo 1, LT = lata, PET = garrafa plástica, CX = caixa, PCT = pacote, UN/UND = unidade, KG = quilo.
Responda SOMENTE com JSON válido, sem texto antes ou depois: {"itens":[{"i":0,"ncm":"","conf":"alta","trocado":false,"motivo":"","confirmar":""}]}. Lista vazia se está tudo certo.`;

const _mesAtual = () => new Date(Date.now() - 4 * 3600 * 1000).toISOString().slice(0, 7);     // horário de Rondônia
const _normDesc = (d) => String(d || '').toUpperCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/\s+/g, ' ').trim();

exports.auditoriaNcm = onCall({ timeoutSeconds: 240, memory: '256MiB' }, async (req) => {
  const quem = await quemChamou(req, false);
  if (quem.perfil === 'contabil' || (quem.perfil !== 'admin' && Array.isArray(quem.modulos) && quem.modulos.includes('sem-fiscal-audtrib'))) {
    throw new HttpsError('permission-denied', 'A Auditoria Tributária do SPED não está liberada para você.');
  }
  const dados = req.data || {};
  const cfgRef = db.doc('config_equipe/auditoria_tributaria');
  const mes = _mesAtual();
  const usoRef = db.doc(`auditoria_ncm_uso/${mes}`);
  const lerCfg = async () => {
    const [c, u] = await Promise.all([cfgRef.get(), usoRef.get()]);
    const lim = c.exists && Number.isFinite(Number(c.data().limite_mes)) ? Math.max(0, Math.floor(Number(c.data().limite_mes))) : 20;
    return { limite: lim, usadas: u.exists ? Number(u.data().usadas) || 0 : 0, mes };
  };
  // Admin: definir o limite do mês
  if (dados.definirLimite !== undefined) {
    if (quem.perfil !== 'admin') throw new HttpsError('permission-denied', 'Só o Admin define o limite.');
    const n = Math.floor(Number(dados.definirLimite));
    if (!Number.isFinite(n) || n < 0 || n > 1000) throw new HttpsError('invalid-argument', 'Limite inválido (0 a 1000 por mês).');
    await cfgRef.set({ limite_mes: n, em: FieldValue.serverTimestamp(), por: quem.email }, { merge: true });
    return lerCfg();
  }
  if (dados.status) return lerCfg();
  // início de uma auditoria: conta no limite do mês e abre a sessão que libera os blocos deste SPED
  if (dados.inicio !== undefined) {
    const total = Math.floor(Number(dados.inicio));
    if (!Number.isFinite(total) || total < 1) throw new HttpsError('invalid-argument', 'Lista de produtos vazia.');
    if (total > 4000) throw new HttpsError('invalid-argument', 'Cadastro grande demais para uma auditoria (máximo de 4.000 produtos).');
    const sessaoRef = db.collection('auditoria_ncm_sessao').doc();
    const r = await db.runTransaction(async (tx) => {
      const [c, u] = await Promise.all([tx.get(cfgRef), tx.get(usoRef)]);
      const lim = c.exists && Number.isFinite(Number(c.data().limite_mes)) ? Math.max(0, Math.floor(Number(c.data().limite_mes))) : 20;
      const usadas = u.exists ? Number(u.data().usadas) || 0 : 0;
      if (usadas >= lim && quem.perfil !== 'admin') return { bloqueado: true, limite: lim, usadas };
      tx.set(usoRef, { usadas: usadas + 1, em: FieldValue.serverTimestamp() }, { merge: true });
      tx.set(sessaoRef, { uid: quem.uid, mes, total, blocos: 0, max_blocos: Math.ceil(total / 150) + 3, em: FieldValue.serverTimestamp() });
      return { sessao: sessaoRef.id, limite: lim, usadas: usadas + 1 };
    });
    if (r.bloqueado) throw new HttpsError('resource-exhausted', `O limite de ${r.limite} auditoria(s) com análise de NCM neste mês já foi usado. Fale com o Admin.`);
    return r;
  }
  // um bloco de até 150 produtos de uma auditoria aberta
  const sid = String(dados.sessao || '');
  if (!/^[A-Za-z0-9]{10,40}$/.test(sid)) throw new HttpsError('invalid-argument', 'Auditoria não iniciada.');
  const sRef = db.doc(`auditoria_ncm_sessao/${sid}`);
  const ok = await db.runTransaction(async (tx) => {
    const s = await tx.get(sRef);
    if (!s.exists || s.data().uid !== quem.uid || s.data().blocos >= s.data().max_blocos) return false;
    tx.update(sRef, { blocos: s.data().blocos + 1 });
    return true;
  });
  if (!ok) throw new HttpsError('permission-denied', 'Esta auditoria já terminou. Comece de novo.');
  const itens = Array.isArray(dados.itens) ? dados.itens.slice(0, 150) : [];
  if (!itens.length) return { itens: [] };
  const limpo = itens.map((x) => ({
    i: Number(x.i) || 0,
    d: String(x.d || '').replace(/\d{9,}/g, '').slice(0, 120),
    n: String(x.n || '').replace(/\D/g, '').slice(0, 8),
    nd: String(x.nd || '').slice(0, 100),
  }));
  const chave = (x) => crypto.createHash('sha1').update(`${_normDesc(x.d)}|${x.n}`).digest('hex');
  const refs = limpo.map((x) => db.doc(`ncm_cache/${chave(x)}`));
  const docs = await db.getAll(...refs);
  const validade = Date.now() - 180 * 86400 * 1000;
  const saida = [], novos = [];
  docs.forEach((d, k) => {
    const v = d.exists ? d.data() : null;
    if (v && v.em && v.em.toMillis && v.em.toMillis() > validade) { if (v.r) saida.push({ ...v.r, i: limpo[k].i }); } else novos.push(limpo[k]);
  });
  if (novos.length) {
    const cfg = await db.doc('config/chat_ia').get();
    const key = cfg.exists ? cfg.data().anthropic_key : null;
    if (!key) throw new HttpsError('failed-precondition', 'Chave ainda não configurada na nuvem (config/chat_ia).');
    const resp = await fetch('https://api.anthropic.com/v1/messages', {
      method: 'POST',
      headers: { 'x-api-key': key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json' },
      body: JSON.stringify({ model: 'claude-sonnet-4-6', max_tokens: 12000, system: SISTEMA_AUDIT_NCM,
        messages: [{ role: 'user', content: JSON.stringify(novos) }] }),
    });
    if (!resp.ok) {
      const t = await resp.text().catch(() => '');
      throw new HttpsError('internal', `Erro na análise dos NCM (${resp.status}): ${t.slice(0, 200)}`);
    }
    const data = await resp.json();
    const texto = (data.content || []).filter((b) => b.type === 'text').map((b) => b.text).join('\n');
    const j = _jsonDe(texto);
    if (!j || !Array.isArray(j.itens)) throw new HttpsError('internal', 'A análise dos NCM voltou incompleta. Tente de novo.');
    const porI = new Map();
    j.itens.forEach((s) => {
      if (!s || !novos.some((x) => x.i === Number(s.i))) return;
      porI.set(Number(s.i), { ncm: String(s.ncm || '').replace(/\D/g, '').slice(0, 8), conf: s.conf === 'alta' ? 'alta' : 'media',
        trocado: s.trocado === true, motivo: String(s.motivo || '').slice(0, 300), confirmar: String(s.confirmar || '').slice(0, 300) });
    });
    const lote = db.batch();
    novos.forEach((x) => {
      const r = porI.get(x.i) || null;
      if (r) saida.push({ ...r, i: x.i });
      lote.set(db.doc(`ncm_cache/${chave(x)}`), { r, em: FieldValue.serverTimestamp() });
    });
    await lote.commit().catch(() => {});
  }
  await db.collection('uso_ia').add({ modulo: 'auditoria-ncm', uid: quem.uid, email: quem.email, itens: limpo.length, novos: novos.length,
    apontados: saida.length, em: FieldValue.serverTimestamp() }).catch(() => {});
  return { itens: saida, novos: novos.length };
});

// ------------------------------------------------------------------ Análise ampla pelo POP (Corretor do SPED Fiscal · só Admin)
// Recebe os achados já calculados no computador (sem CNPJ e sem nomes de empresa/fornecedor) e o texto do POP guardado
// em segredos_admin/pop_icms. Devolve explicações, parecer, classificação das bonificações, leitura dos rodapés do
// Simples Nacional e o texto do Word de observação ao cliente. Só roda quando o Admin clica em "Analisar com IA".
const { SISTEMA_POP } = require('./popPrompt');

function _jsonDe(texto) {
  const t = String(texto || '').trim();
  try { return JSON.parse(t); } catch (_) {}
  const a = t.indexOf('{'), b = t.lastIndexOf('}');
  if (a >= 0 && b > a) { try { return JSON.parse(t.slice(a, b + 1)); } catch (_) {} }
  return null;
}

exports.analisePop = onCall({ timeoutSeconds: 300, memory: '512MiB' }, async (req) => {
  const quem = await quemChamou(req, true);
  const dados = req.data?.dados;
  if (!dados || !Array.isArray(dados.itens)) throw new HttpsError('invalid-argument', 'Sem os achados da análise.');
  const corpo = JSON.stringify(dados);
  // segurança extra: nada com cara de CNPJ/CPF sai daqui para a IA
  const limpo = corpo.replace(/\d{2}\.?\d{3}\.?\d{3}\/?\d{4}-?\d{2}/g, '[CNPJ]').replace(/\d{3}\.\d{3}\.\d{3}-\d{2}/g, '[CPF]');
  if (limpo.length > 180000) throw new HttpsError('invalid-argument', 'Análise grande demais para enviar de uma vez.');
  const pop = await db.doc('segredos_admin/pop_icms').get();
  const textoPop = pop.exists ? String(pop.data().texto || '') : '';
  if (!textoPop) throw new HttpsError('failed-precondition', 'O POP ainda não está na nuvem.');
  const cfg = await db.doc('config/chat_ia').get();
  const chave = cfg.exists ? cfg.data().anthropic_key : null;
  if (!chave) throw new HttpsError('failed-precondition', 'Chave ainda não configurada na nuvem (config/chat_ia).');
  const resp = await fetch('https://api.anthropic.com/v1/messages', {
    method: 'POST',
    headers: { 'x-api-key': chave, 'anthropic-version': '2023-06-01', 'content-type': 'application/json' },
    body: JSON.stringify({
      model: 'claude-sonnet-4-6', max_tokens: 12000,
      system: [{ type: 'text', text: SISTEMA_POP }, { type: 'text', text: `MANUAL DE PROCESSO OPERACIONAL PADRÃO (POP) DO ESCRITÓRIO:\n\n${textoPop.slice(0, 60000)}` }],
      messages: [{ role: 'user', content: `Achados da conferência do SPED (período ${dados.periodo || ''}, UF ${dados.uf || ''}):\n\n${limpo}` }],
    }),
  });
  if (!resp.ok) {
    const t = await resp.text().catch(() => '');
    throw new HttpsError('internal', `Erro na análise (${resp.status}): ${t.slice(0, 200)}`);
  }
  const data = await resp.json();
  const texto = (data.content || []).filter((b) => b.type === 'text').map((b) => b.text).join('\n');
  const ia = _jsonDe(texto);
  if (!ia) throw new HttpsError('internal', 'A resposta da análise veio fora do formato. Tente de novo.');
  await db.collection('uso_ia').add({ modulo: 'analise_pop', uid: quem.uid, email: quem.email, periodo: String(dados.periodo || ''),
    itens: dados.itens.length, tokens_in: data.usage?.input_tokens || 0, tokens_out: data.usage?.output_tokens || 0,
    em: FieldValue.serverTimestamp() }).catch(() => {});
  return { ia, uso: data.usage || {} };
});
