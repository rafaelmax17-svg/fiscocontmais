'use strict';
// Corretor de XMLs (Notas e documentos · só com liberação do Admin: módulo fiscal-xmlcorr).
// Achado real (Rafael, 02/12/2026): NFS-e nacional com o tomador só com CPF e nome, sem endereço — o Domínio recusa a
// importação ("UF do cliente inválida", "Estado '' não está cadastrado", país não encontrado).
// O que faz: nas NFS-e do padrão nacional (tomador sem <end>) e nas NF-e modelo 55 (destinatário sem <enderDest> ou sem UF),
// inclui o endereço do cliente com o MUNICÍPIO, a UF e o CEP do EMITENTE; rua "NAO INFORMADO", número "S/N",
// bairro "NAO INFORMADO" (não dá a entender que o cliente mora no endereço do emitente).
// Nunca altera o original: grava uma CÓPIA em "XML corrigidos (importar no Dominio)" + relatório (CSV).
// A assinatura digital da cópia deixa de valer — ela serve só para importar no Domínio.
// Cliente do exterior (NIF / idEstrangeiro) não é tocado: endereço do emitente não serve para ele.
const fs = require('fs');
const path = require('path');

const PASTA_SAIDA = 'XML corrigidos (importar no Dominio)';
const RELATORIO = 'Relatorio das correcoes.csv';
const NI = 'NAO INFORMADO';
const NS_NFSE = 'http://www.sped.fazenda.gov.br/nfse';
const NS_NFE = 'http://www.portalfiscal.inf.br/nfe';

const tag = (txt, nome) => { const m = new RegExp(`<(?:\\w+:)?${nome}(?:\\s[^>]*)?>([^<]*)</(?:\\w+:)?${nome}>`).exec(txt || ''); return m ? m[1].trim() : ''; };
const bloco = (txt, nome) => {
  const m = new RegExp(`<((?:\\w+:)?)${nome}(\\s[^>]*)?>([\\s\\S]*?)</\\1${nome}>`).exec(txt || '');
  return m ? { pre: m[1], inner: m[3], ini: m.index, fim: m.index + m[0].length, todo: m[0], abre: `<${m[1]}${nome}${m[2] || ''}>` } : null;
};
const tem = (txt, nome) => new RegExp(`<(?:\\w+:)?${nome}[\\s>/]`).test(txt || '');
const fmtDoc = (d) => { const s = String(d || '').replace(/\D/g, ''); if (s.length === 11) return s.replace(/(\d{3})(\d{3})(\d{3})(\d{2})/, '$1.$2.$3-$4'); if (s.length === 14) return s.replace(/(\d{2})(\d{3})(\d{3})(\d{4})(\d{2})/, '$1.$2.$3/$4-$5'); return s; };
const UF_IBGE = { 11: 'RO', 12: 'AC', 13: 'AM', 14: 'RR', 15: 'PA', 16: 'AP', 17: 'TO', 21: 'MA', 22: 'PI', 23: 'CE', 24: 'RN', 25: 'PB', 26: 'PE', 27: 'AL', 28: 'SE', 29: 'BA',
  31: 'MG', 32: 'ES', 33: 'RJ', 35: 'SP', 41: 'PR', 42: 'SC', 43: 'RS', 50: 'MS', 51: 'MT', 52: 'GO', 53: 'DF' };

// insere `novo` dentro do bloco, logo depois do primeiro dos campos `apos` que existir (senão, antes do 1º de `antes`, senão no fim)
function inserir(b, novo, apos, antes) {
  for (const n of apos) {
    const m = new RegExp(`</(?:\\w+:)?${n}>`).exec(b.inner);
    if (m) return b.inner.slice(0, m.index + m[0].length) + novo + b.inner.slice(m.index + m[0].length);
  }
  for (const n of antes) {
    const m = new RegExp(`<(?:\\w+:)?${n}[\\s>]`).exec(b.inner);
    if (m) return b.inner.slice(0, m.index) + novo + b.inner.slice(m.index);
  }
  return b.inner + novo;
}

function corrigirNfse(txt) {
  const inf = bloco(txt, 'infNFSe') || { inner: txt };
  const toma = bloco(txt, 'toma');
  const num = tag(inf.inner, 'nNFSe') || tag(txt, 'nDPS');
  const emitB = bloco(inf.inner, 'emit');
  const emitNome = tag(emitB && emitB.inner, 'xNome');
  const base = { tipo: 'NFS-e', numero: num, emitente: emitNome, emitenteDoc: fmtDoc(tag(emitB && emitB.inner, 'CNPJ') || tag(emitB && emitB.inner, 'CPF')) };
  if (!toma) return { ...base, status: 'ok', motivo: 'sem tomador na nota' };
  const cli = { cliente: tag(toma.inner, 'xNome'), clienteDoc: fmtDoc(tag(toma.inner, 'CNPJ') || tag(toma.inner, 'CPF')) };
  if (tem(toma.inner, 'end')) return { ...base, ...cli, status: 'ok' };
  if (tem(toma.inner, 'NIF') || tem(toma.inner, 'cNaoNIF')) return { ...base, ...cli, status: 'atencao', motivo: 'tomador do exterior sem endereço: o endereço do emitente não serve — confira manualmente' };
  const ender = bloco(emitB && emitB.inner, 'enderNac') || bloco(bloco(txt, 'prest') && bloco(txt, 'prest').inner, 'endNac');
  const cMun = tag(ender && ender.inner, 'cMun'); const cep = tag(ender && ender.inner, 'CEP').replace(/\D/g, '');
  if (!/^\d{7}$/.test(cMun)) return { ...base, ...cli, status: 'atencao', motivo: 'o emitente não traz o município no XML: não dá para completar' };
  const uf = tag(ender.inner, 'UF') || UF_IBGE[cMun.slice(0, 2)] || '';
  const p = toma.pre;
  const end = `<${p}end><${p}endNac><${p}cMun>${cMun}</${p}cMun>${cep ? `<${p}CEP>${cep}</${p}CEP>` : ''}</${p}endNac>`
    + `<${p}xLgr>${NI}</${p}xLgr><${p}nro>S/N</${p}nro><${p}xBairro>${NI}</${p}xBairro></${p}end>`;
  const inner = inserir(toma, end, ['xNome', 'IM', 'CAEPF', 'CPF', 'CNPJ'], ['fone', 'email']);
  const novo = txt.slice(0, toma.ini) + toma.abre + inner + `</${p}toma>` + txt.slice(toma.fim);
  const mun = tag(inf.inner, 'cLocEmi') === cMun ? tag(inf.inner, 'xLocEmi') : '';
  return { ...base, ...cli, status: 'corrigido', texto: novo,
    incluido: `endereço do tomador: município ${mun ? `${mun} (${cMun})` : cMun}${uf ? `/${uf}` : ''}${cep ? `, CEP ${cep}` : ''}, rua ${NI}, nº S/N, bairro ${NI}` };
}

function corrigirNfe(txt) {
  const mod = tag(txt, 'mod');
  const emitB = bloco(txt, 'emit');
  const ide = bloco(txt, 'ide');
  const base = { tipo: mod === '65' ? 'NFC-e' : 'NF-e', numero: tag(ide && ide.inner, 'nNF'), emitente: tag(emitB && emitB.inner, 'xNome'),
    emitenteDoc: fmtDoc(tag(emitB && emitB.inner, 'CNPJ') || tag(emitB && emitB.inner, 'CPF')) };
  if (mod !== '55') return { ...base, status: 'ignorado', motivo: 'NFC-e (consumidor final): fora da correção' };
  const dest = bloco(txt, 'dest');
  if (!dest) return { ...base, status: 'ok', motivo: 'sem destinatário' };
  const cli = { cliente: tag(dest.inner, 'xNome'), clienteDoc: fmtDoc(tag(dest.inner, 'CNPJ') || tag(dest.inner, 'CPF')) };
  const ed = bloco(dest.inner, 'enderDest');
  if (ed && /^[A-Z]{2}$/.test(tag(ed.inner, 'UF')) && /^\d{7}$/.test(tag(ed.inner, 'cMun'))) return { ...base, ...cli, status: 'ok' };
  if (tem(dest.inner, 'idEstrangeiro')) return { ...base, ...cli, status: 'atencao', motivo: 'destinatário do exterior sem endereço: o endereço do emitente não serve — confira manualmente' };
  const ee = bloco(emitB && emitB.inner, 'enderEmit');
  const cMun = tag(ee && ee.inner, 'cMun'); const xMun = tag(ee && ee.inner, 'xMun'); const uf = tag(ee && ee.inner, 'UF'); const cep = tag(ee && ee.inner, 'CEP').replace(/\D/g, '');
  if (!/^\d{7}$/.test(cMun) || !uf) return { ...base, ...cli, status: 'atencao', motivo: 'o emitente não traz município/UF no XML: não dá para completar' };
  const p = dest.pre;
  const v = (n, padrao) => (ed && tag(ed.inner, n)) || padrao;      // mantém rua, número, bairro e fone que já existirem
  const fone = ed && tag(ed.inner, 'fone');
  const novoEnd = `<${p}enderDest><${p}xLgr>${v('xLgr', NI)}</${p}xLgr><${p}nro>${v('nro', 'S/N')}</${p}nro>`
    + (ed && tag(ed.inner, 'xCpl') ? `<${p}xCpl>${tag(ed.inner, 'xCpl')}</${p}xCpl>` : '')
    + `<${p}xBairro>${v('xBairro', NI)}</${p}xBairro><${p}cMun>${cMun}</${p}cMun><${p}xMun>${xMun}</${p}xMun><${p}UF>${uf}</${p}UF>`
    + `${cep ? `<${p}CEP>${cep}</${p}CEP>` : ''}<${p}cPais>1058</${p}cPais><${p}xPais>BRASIL</${p}xPais>${fone ? `<${p}fone>${fone}</${p}fone>` : ''}</${p}enderDest>`;
  let inner;
  if (ed) inner = dest.inner.slice(0, ed.ini) + novoEnd + dest.inner.slice(ed.fim);
  else inner = inserir(dest, novoEnd, ['xNome', 'idEstrangeiro', 'CPF', 'CNPJ'], ['indIEDest', 'IE', 'ISUF', 'IM', 'email']);
  const novo = txt.slice(0, dest.ini) + dest.abre + inner + `</${p}dest>` + txt.slice(dest.fim);
  return { ...base, ...cli, status: 'corrigido', texto: novo,
    incluido: `endereço do destinatário: município ${xMun} (${cMun})/${uf}${cep ? `, CEP ${cep}` : ''}, país Brasil`
      + (ed ? ' (rua, número e bairro que já vinham foram mantidos)' : `, rua ${NI}, nº S/N, bairro ${NI}`) };
}

function lerTexto(arq) {
  const buf = fs.readFileSync(arq);
  const bom = buf[0] === 0xef && buf[1] === 0xbb && buf[2] === 0xbf;
  const cab = buf.slice(0, 200).toString('latin1');
  const enc = /encoding=["']ISO-8859-1|encoding=["']windows-1252/i.test(cab) ? 'latin1' : 'utf8';
  return { txt: buf.slice(bom ? 3 : 0).toString(enc), enc, bom };
}

function corrigirArquivo(arq) {
  let lido;
  try { lido = lerTexto(arq); } catch (e) { return { status: 'erro', motivo: `não consegui ler: ${e.message}` }; }
  const { txt } = lido;
  let r;
  if (txt.includes(NS_NFSE) || /<(?:\w+:)?(NFSe|DPS)[\s>]/.test(txt)) r = corrigirNfse(txt);
  else if (txt.includes(NS_NFE) || /<(?:\w+:)?infNFe[\s>]/.test(txt)) {
    if (/<(?:\w+:)?(procEventoNFe|evento)[\s>]/.test(txt) && !/<(?:\w+:)?infNFe[\s>]/.test(txt)) return { status: 'ignorado', motivo: 'XML de evento' };
    r = corrigirNfe(txt);
  } else return { status: 'ignorado', motivo: 'não é NF-e nem NFS-e do padrão nacional' };
  return { ...r, enc: lido.enc, bom: lido.bom };
}

function listarXml(pasta, saida, out = []) {
  for (const n of fs.readdirSync(pasta, { withFileTypes: true })) {
    const p = path.join(pasta, n.name);
    if (n.isDirectory()) { if (path.resolve(p) !== path.resolve(saida)) listarXml(p, saida, out); } else if (/\.xml$/i.test(n.name)) out.push(p);
  }
  return out;
}

const csv = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;

// origem: { pasta } ou { arquivos: [...] }
function corrigir(origem, progresso = () => {}) {
  const raiz = origem.pasta || path.dirname((origem.arquivos || [])[0] || '');
  if (!raiz) return { error: 'Escolha a pasta ou os arquivos XML.' };
  const saida = path.join(raiz, PASTA_SAIDA);
  const arquivos = origem.pasta ? listarXml(origem.pasta, saida) : origem.arquivos.filter((a) => /\.xml$/i.test(a));
  if (!arquivos.length) return { error: 'Não encontrei nenhum XML ali.' };
  const res = { lidos: arquivos.length, corrigidos: [], atencao: [], erros: [], ok: 0, ignorados: 0, saida, relatorio: '' };
  arquivos.forEach((arq, i) => {
    if (i % 25 === 0) progresso({ i, total: arquivos.length });
    const r = corrigirArquivo(arq);
    const rel = path.relative(raiz, arq);
    const item = { arquivo: rel, tipo: r.tipo || '', numero: r.numero || '', emitente: r.emitente || '', emitenteDoc: r.emitenteDoc || '',
      cliente: r.cliente || '', clienteDoc: r.clienteDoc || '', motivo: r.motivo || '', incluido: r.incluido || '' };
    if (r.status === 'corrigido') {
      try {
        const destino = path.join(saida, rel);
        fs.mkdirSync(path.dirname(destino), { recursive: true });
        const corpo = Buffer.from(r.texto, r.enc === 'latin1' ? 'latin1' : 'utf8');
        fs.writeFileSync(destino, r.bom ? Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), corpo]) : corpo);
        res.corrigidos.push(item);
      } catch (e) { res.erros.push({ ...item, motivo: `não consegui gravar a cópia: ${e.message}` }); }
    } else if (r.status === 'atencao') res.atencao.push(item);
    else if (r.status === 'erro') res.erros.push(item);
    else if (r.status === 'ignorado') res.ignorados += 1;
    else res.ok += 1;
  });
  if (res.corrigidos.length || res.atencao.length) {
    const linhas = [['Situação', 'Arquivo', 'Tipo', 'Número', 'Emitente', 'CNPJ/CPF emitente', 'Cliente', 'CNPJ/CPF cliente', 'O que foi incluído / motivo'].map(csv).join(';')];
    res.corrigidos.forEach((x) => linhas.push(['Corrigido (cópia)', x.arquivo, x.tipo, x.numero, x.emitente, x.emitenteDoc, x.cliente, x.clienteDoc, x.incluido].map(csv).join(';')));
    res.atencao.forEach((x) => linhas.push(['Não corrigido — conferir', x.arquivo, x.tipo, x.numero, x.emitente, x.emitenteDoc, x.cliente, x.clienteDoc, x.motivo].map(csv).join(';')));
    try {
      fs.mkdirSync(saida, { recursive: true });
      res.relatorio = path.join(saida, RELATORIO);
      fs.writeFileSync(res.relatorio, '﻿' + linhas.join('\r\n') + '\r\n', 'utf8');
    } catch (e) { res.erros.push({ arquivo: RELATORIO, motivo: `não consegui gravar o relatório: ${e.message}` }); res.relatorio = ''; }
  }
  if (!res.corrigidos.length) res.saida = '';
  progresso({ i: arquivos.length, total: arquivos.length });
  return res;
}

module.exports = { corrigir, corrigirArquivo, corrigirNfse, corrigirNfe, PASTA_SAIDA };
