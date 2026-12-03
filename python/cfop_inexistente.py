# -*- coding: utf-8 -*-
"""CFOP de entrada que não existe — x.103 a x.108 → x.102 (ou x.101) (Corretor do SPED Fiscal).

De onde vem: o fornecedor emite com CFOP de saída sem par na entrada e o lançamento só troca o 1º dígito:
  5.103 / 6.103  Venda de produção do estabelecimento, efetuada fora do estabelecimento
  5.104 / 6.104  Venda de mercadoria adquirida ou recebida de terceiros, efetuada fora do estabelecimento
  5.105 / 6.105  Venda de produção do estabelecimento que não deva por ele transitar
  5.106 / 6.106  Venda de mercadoria adquirida ou recebida de terceiros, que não deva por ele transitar
  5.107 / 6.107  Venda de produção do estabelecimento, destinada a não contribuinte
  5.108 / 6.108  Venda de mercadoria adquirida ou recebida de terceiros, destinada a não contribuinte
Os códigos 1.103 a 1.108 e 2.103 a 2.108 NÃO existem na Tabela de CFOP (Convênio s/nº de 1970, Anexo, redação do Ajuste
SINIEF 07/2001): o PVA e o Domínio recusam ("CFOP 1104 não está cadastrado"). Para quem compra, é compra comum:
  1.102 / 2.102  Compra para comercialização (padrão)  ·  1.101 / 2.101  Compra para industrialização ou produção rural
O 1º dígito continua o mesmo (1 dentro do estado, 2 outro estado). Se o produto for de uso e consumo, a etapa seguinte
("Uso e consumo lançado como revenda") ainda leva o item para x.556 / x.407.

Onde muda: C170 (CFOP do item) e C190 (resumo da nota, somado ao x.102 que já existir ou dividido quando só parte do grupo
muda — mesma rotina do combustível). Nota sem C170: troca o CFOP do C190. Nada muda em valor de imposto.
Gera arquivo NOVO; o original nunca é alterado.
"""
import combustivel_cfop as cc

ERRADOS = {'103', '104', '105', '106', '107', '108'}
CANC = cc.CANC
DESTINOS = {'102': 'compra para comercialização', '101': 'compra para industrialização'}


def origem(cf):
    return len(cf or '') == 4 and cf[:1] in '12' and cf[1:] in ERRADOS


def analisar_texto(texto, xmls=None):
    linhas = texto.splitlines()
    fim = next((i for i, l in enumerate(linhas) if l.startswith('|9999|')), None)
    if fim is not None:
        linhas = linhas[:fim + 1]
    p200, p150, docs = cc._estrutura(linhas)
    itens, notas = [], set()
    for k, d in enumerate(docs):
        c = d['c']
        if len(c) < 12 or c[2] != '0' or c[6] in CANC:
            continue
        nota = {'doc': k, 'num': c[8], 'serie': c[7], 'forn': p150.get(c[4], c[4]), 'data': cc._data(c[10]), 'chave': d['chave']}
        # id estável (chave ou nº/série/participante): etapas anteriores podem tirar notas do arquivo e mudar o índice
        nid = (d['chave'] or '').strip() or f'{c[8]}/{c[7]}/{c[4]}'
        if d['c170']:
            for i, x in d['c170']:
                if len(x) < 15 or not origem(x[11]):
                    continue
                descr = p200.get(x[3], ('', ''))[0] or (x[4] if len(x) > 4 else '')
                itens.append({**nota, 'id': f'{nid}#{x[2]}', 'ref': f'{k}:{x[2]}', 'item': x[2], 'cod': x[3], 'descr': descr, 'cfop_de': x[11],
                              'cfop_para': x[11][:1] + '102', 'cst': x[10], 'valor': round(cc._f(x[7]) - cc._f(x[8]), 2), 'origem': 'C170'})
                notas.add(k)
            continue
        for i, x in d['c190']:
            if len(x) > 5 and origem(x[3]):
                itens.append({**nota, 'id': f'{nid}#*', 'ref': f'{k}:*', 'item': '', 'cod': '', 'descr': 'nota sem itens (C170) — resumo C190', 'cfop_de': x[3],
                              'cfop_para': x[3][:1] + '102', 'cst': x[2], 'valor': round(cc._f(x[5]), 2), 'origem': 'C190'})
                notas.add(k)
                break
    return {'itens': itens, 'pendencias': [],
            'resumo': {'itens': len(itens), 'notas': len(notas), 'valor': round(sum(i['valor'] for i in itens), 2)}}


def _analisar_ref(texto, xmls=None):
    a = analisar_texto(texto, xmls)
    return {**a, 'itens': [{**i, 'id': i['ref']} for i in a['itens']]}


def aplicar_texto(texto, escolhas, xmls=None):
    """escolhas: {id do item (chave#NUM_ITEM ou chave#*): '102' | '101' (ou o CFOP inteiro, ex. '1102')} — ou lista de ids
    (todos x.102). -> (texto_novo, resumo)."""
    if isinstance(escolhas, (list, tuple, set)):
        escolhas = {i: '102' for i in escolhas}
    tot = {'itens': 0, 'notas': 0, 'c190_divididos': 0, 'avisos': []}
    notas = set()
    for dest in ('102', '101'):
        quer = {i for i, v in escolhas.items() if str(v)[-3:] == dest}
        ids = list(dict.fromkeys(i['ref'] for i in analisar_texto(texto, xmls)['itens'] if i['id'] in quer))
        if not ids:
            continue
        texto, r = cc.troca_cfop(texto, ids, xmls, _analisar_ref, origem, lambda cf, cst, d=dest: cf[:1] + d, '',
                                 'de CFOP inexistente')
        tot['itens'] += r['itens']
        tot['c190_divididos'] += r['c190_divididos']
        tot['avisos'] += [a for a in r['avisos'] if a not in tot['avisos']]
        notas |= {i.split(':', 1)[0] for i in ids}
    tot['notas'] = len(notas) if tot['itens'] else 0
    return texto, tot
