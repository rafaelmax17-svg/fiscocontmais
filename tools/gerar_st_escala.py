# -*- coding: utf-8 -*-
"""Gera python/st_ro_escala.py — RICMS/RO, Anexo VI, Parte 4, Tabela I: bens e mercadorias fabricados em ESCALA INDUSTRIAL
NÃO RELEVANTE (Convênio ICMS 142/18, Anexo XXVII), só os itens vigentes (revogados e redações anteriores fora).

Uso: pdftotext -layout "ANEXO-VI---ST---Consolid.-ate-Dec.-31963-26.pdf" a6.txt
     python tools/gerar_st_escala.py a6.txt "Dec. 31.963/26" > python/st_ro_escala.py
"""
import re
import sys

C = re.compile(r'^\s{0,12}(?:\d+\s+)?(\d{2}\.\d{3}\.\d{2})(?=\s|$)')


def gerar(texto):
    T = texto.split('\n')
    ini = next(i for i, l in enumerate(T) if re.match(r'^\s*PARTE 4\s*$', l))
    fim = next(i for i in range(ini + 5, len(T)) if re.match(r'^\s*TABELA II\s*$', T[i]))
    vig, rev = set(), set()
    linhas = {}                                   # linha -> CEST da linha do item
    for i in range(ini, fim):
        l = T[i]
        if re.search(r'Reda\S*\s+(anterior|original)', l, re.I):
            continue
        m = C.match(l)
        if m:
            linhas[i] = m.group(1)
            vig.add(m.group(1))
    idx = sorted(linhas)
    # "REVOGADO" é o começo do texto da célula: vale para o primeiro item logo abaixo (até 3 linhas); senão, o de cima
    for j in range(ini, fim):
        if 'REVOGAD' not in T[j].upper() or re.search(r'Reda\S*\s+(anterior|original)', T[j], re.I):
            continue
        abaixo = next((k for k in idx if j <= k <= j + 3), None)
        acima = next((k for k in reversed(idx) if j - 3 <= k < j), None)
        alvo = abaixo if abaixo is not None else acima
        if alvo is not None:
            rev.add(linhas[alvo])
    return sorted(vig - rev), sorted(rev)


if __name__ == '__main__':
    with open(sys.argv[1], encoding='utf-8') as fh:
        vig, rev = gerar(fh.read())
    ver = sys.argv[2] if len(sys.argv) > 2 else ''
    print('# -*- coding: utf-8 -*-')
    print('# GERADO por tools/gerar_st_escala.py — RICMS/RO, Anexo VI, Parte 4, Tabela I (escala industrial não relevante).')
    print('# Regra (Anexo VI, art. 11, V e § 7º; art. 34): na operação INTERESTADUAL com produto desta tabela fabricado por')
    print('# contribuinte credenciado (Simples Nacional, receita até R$ 180 mil, estabelecimento único, credenciado pela CRE) o')
    print('# remetente não retém a ST — o ICMS-ST cabe ao DESTINATÁRIO de RO, lançado na entrada no Estado.')
    print(f'VERSAO = {ver!r}')
    print(f'CEST = {set(vig)!r}')
    print(f'REVOGADOS = {set(rev)!r}')
