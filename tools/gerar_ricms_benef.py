# -*- coding: utf-8 -*-
"""Gera python/ricms_ro_benef.py (benefícios do ICMS de RO por NCM) a partir dos anexos consolidados do RICMS/RO.

Uso:  pdftotext -layout "ANEXO-I---ISENCAO-Consolid.-ate-Dec.-31657-26.pdf" a1.txt
      pdftotext -layout "ANEXO-II---REDUCAO-DA-BASE-DE-CALCULO---Consolid.-ate-Dec.-31618-26.pdf" a2.txt
      python tools/gerar_ricms_benef.py I:a1.txt:"Dec. 31.657/26" II:a2.txt:"Dec. 31.618/26" [III:a3.txt:"..."] [V:a5.txt:"..."]

Regras (pedido do Rafael: sempre descartar o que está revogado e as redações anteriores):
  • itens das Partes 2 (prazo indeterminado) e 3 (prazo determinado); item que começa com "REVOGADO" fica fora;
  • os blocos "Redação anterior / Redação original" são descartados (só o texto atual conta);
  • Parte 3: a vigência é a maior data da coluna VIGÊNCIA (a atual; as outras são prorrogações antigas);
  • NCM: os códigos citados no texto atual do item e os das tabelas das Partes 4 e 5 ligadas ao item
    ("ITEM xx DA PARTE y"); linha de tabela revogada fica fora;
  • só entram na auditoria os itens com NCM — os que a lei descreve só pelo nome do produto ficam listados em
    SEM_NCM (para consulta), sem classificar produto nenhum por palpite.
"""
import re
import sys
import json
import pprint

ROMANO = {'I': 'Isenção', 'II': 'Redução de base de cálculo', 'III': 'Diferimento', 'V': 'Suspensão'}
DATA = re.compile(r'(\d{2})/(\d{2})/(\d{4})\s*$')
RED = re.compile(r'Reda\S*\s+(anterior|original)', re.I)
NCM_TXT = re.compile(r'(?<![\d.,/])(\d{4}\.\d{2}(?:\.\d{2})?|\d{4}\.\d)(?![\d,/]|\.\d)')
NCM_FIM = re.compile(r'(?:^|\s)(\d{4}(?:\.\d{1,2}){0,2})\s*$')
INICIO = re.compile(r'^\s{0,10}(\d{1,3})\.?\s+(?!\(\s*[a-zç]+\s*\))(\S.*)$')


def _partes(T):
    marcas = [(i, int(m.group(1))) for i, l in enumerate(T) for m in [re.match(r'^\s*PARTE\s+(\d)\s*$', l)] if m]
    out = {}
    for k, (i, p) in enumerate(marcas):
        fim = marcas[k + 1][0] if k + 1 < len(marcas) else len(T)
        out.setdefault(p, (i, fim))
    return out


DATA_COL = re.compile(r'(?<!\S)(\d{2})/(\d{2})/(\d{4})(?=\s|$)')


def _limpa(linhas):
    """Tira os blocos de redação anterior/original e as datas da coluna VIGÊNCIA; devolve (texto, datas).
    As datas da coluna (dd/mm/aaaa depois de 2+ espaços) são todas guardadas — inclusive as que caem em linhas de
    redação anterior —, porque a vigência atual é a MAIOR delas."""
    out, datas, pulando = [], [], False
    for l in linhas:
        for m in DATA_COL.finditer(l):
            datas.append(m.group(3) + m.group(2) + m.group(1))
        l = DATA_COL.sub(' ', l)
        s = l.strip()
        if RED.search(s):
            pulando = True
            continue
        if pulando:
            if not s or re.match(r'^(Nota|Prorrogad|[IVX]+ -)', s):
                pulando = False
            else:
                continue
        out.append(s)
    return re.sub(r'\s+', ' ', ' '.join(out)).strip(), datas


def _itens(T, ini, fim):
    itens, atual, ultimo = [], None, 0
    for l in T[ini:fim]:
        m = INICIO.match(l)
        if m:
            n = int(m.group(1))
            if ultimo < n <= ultimo + 8 and not re.match(r'^\(?\s*(doze|seis|trinta|dez|cinco|vinte)', m.group(2), re.I):
                # célula de tabela com o número centralizado: as primeiras linhas do texto vêm ANTES da linha do número.
                # Puxa de volta as linhas do item anterior depois da última linha em branco (se não forem nota/redação).
                ini_txt = []
                if atual is not None:
                    L = atual['linhas']
                    # 1º: linha com a data da coluna VIGÊNCIA nas últimas 3 (a data fica na 1ª linha da célula)
                    k = next((j for j in range(len(L) - 1, max(len(L) - 4, 0) - 1, -1) if DATA_COL.search(L[j])
                              and not re.match(r'^\s*(Nota|Reda|Prorrog)', L[j], re.I)), None)
                    if k is None:   # 2º: depois da última linha em branco
                        b = max((j for j, x in enumerate(L) if not x.strip()), default=-1)
                        cauda = L[b + 1:]
                        if b >= 0 and 0 < len(cauda) <= 3 and not any(re.match(r'^\s*(Nota|Reda|Prorrog|[IVX]+ -|REVOG)', x, re.I) for x in cauda):
                            k = b + 1
                    if k is None and len(L) >= 2:   # 3º: última linha começa frase nova (maiúscula) depois de um ponto
                        u, a = L[-1].strip(), L[-2].strip()
                        if (u[:1].isupper() and not re.match(r'^(Nota|Reda|Prorrog|[IVX]+ -|REVOG)', u, re.I)
                                and (not a or a.endswith(('.', ';', ':')))):
                            k = len(L) - 1
                    if k is not None and k > 0:
                        ini_txt, atual['linhas'] = L[k:], L[:k]
                atual = {'n': n, 'linhas': ini_txt + [m.group(2)]}
                itens.append(atual)
                ultimo = n
                continue
        if atual is not None:
            atual['linhas'].append(l)
    return itens


def _tabelas(T, ini, fim):
    """[(item, parte, [ncm...], nome)] das tabelas da Parte 4/5."""
    heads = [i for i in range(ini, fim) if re.match(r'^\s*TABELA\s+\d+\s*$', T[i])]
    out = []
    for k, h in enumerate(heads):
        b = heads[k + 1] if k + 1 < len(heads) else fim
        ref = None
        nome = next((T[j].strip() for j in range(h + 1, min(h + 4, b)) if T[j].strip()), '')
        for j in range(h, min(h + 12, b)):
            m = re.search(r'ITEM\s+(\d+)\s+DA\s+PARTE\s+(\d)', T[j])
            if m:
                ref = (int(m.group(1)), m.group(2))
                break
        if not ref:
            continue
        ncms, pulando = [], False
        for l in T[h:b]:
            s = l.strip()
            if RED.search(s):
                pulando = True
                continue
            if pulando and (not s or re.match(r'^\d', s)):
                pulando = False
            if pulando or 'REVOGAD' in s.upper():
                continue
            m = NCM_FIM.search(l)
            if m:
                cod = m.group(1)
                if '.' not in cod and not re.search(r'\s{3,}' + cod + r'\s*$', l):
                    continue
                ncms.append(cod.replace('.', ''))
        out.append((ref[0], ref[1], ncms, nome))
    return out


def _pct(txt):
    m = re.search(r'carga tribut\S+[^%]{0,90}?(\d+(?:,\d+)?)\s*%', txt, re.I)
    if m:
        pcs = set(re.findall(r'(\d+(?:,\d+)?)\s*%', txt[:500]))
        return {'carga': float(m.group(1).replace(',', '.'))} if len(pcs) == 1 else {'cargas': sorted(pcs)}
    m = re.search(r'^\s*(?:\d+\.\s*)?(?:Para|reduzida para)\s+(\d+(?:,\d+)?)\s*%', txt, re.I)
    if m:
        return {'base_pct': float(m.group(1).replace(',', '.'))}
    m = re.search(r'^\s*(?:\d+\.\s*)?Em\s+(\d+(?:,\d+)?)\s*%', txt, re.I)
    if m:
        return {'reducao': float(m.group(1).replace(',', '.'))}
    return {}


def _operacoes(txt):
    t = txt.lower()[:400]
    if 'interna' in t and 'interestadua' not in t:
        return 'internas'
    if 'interestadua' in t and 'interna' not in t:
        return 'interestaduais'
    return 'todas'


def gerar(anexo, texto):
    T = texto.split('\n')
    P = _partes(T)
    regras, sem_ncm, revogados = [], [], []
    tabs = []
    for p in (4, 5):
        if p in P:
            tabs += _tabelas(T, *P[p])
    for parte in (2, 3):
        if parte not in P:
            continue
        for it in _itens(T, *P[parte]):
            txt, datas = _limpa(it['linhas'])
            num = f"{it['n']:02d}"
            if txt.upper().startswith('REVOGAD'):
                revogados.append(f'{parte}.{num}')
                continue
            ncm = [c.replace('.', '') for c in NCM_TXT.findall(txt.split(' Nota ')[0])]
            nomes = []
            for (ti, tp, tn, nome) in tabs:
                if ti == it['n'] and tp == str(parte):
                    ncm += tn
                    nomes.append(nome)
            ncm = sorted(set(x for x in ncm if len(x) >= 4))
            ate = max(datas) if (parte == 3 and datas) else ''
            corpo = txt.split(' Nota ')[0]
            desc = (corpo[:240] + '…') if len(corpo) > 240 else corpo
            reg = {'anexo': anexo, 'parte': str(parte), 'item': num, 'ncm': ncm, 'desc': desc,
                   'condicao': desc, 'operacoes': _operacoes(corpo), 'ate': ate, 'tabelas': nomes}
            reg.update(_pct(corpo))
            # só importação/entrada do exterior: não vale para as saídas nem para as compras no país
            reg['so_importacao'] = bool(re.match(r'^(No desembaraço|A importação|O recebimento|As importações|As operações de importação|'
                                                 r'Na entrada|A entrada)', corpo, re.I))
            # benefício que depende do destinatário, de programa, de termo de acordo ou de outra condição fora da nota
            reg['condicionado'] = bool(re.search(r'destinad[oa]s?\s+(a|ao|à|às|aos)\s+(órg|entidade|instituiç|empresa|hospita|programa|pessoa|'
                                                 r'portador|consumidor|produtor|estabelecimento|uso)|desde que|condicionad|Termo de Acordo|vinculad|'
                                                 r'sem similar|Programa|exclusivamente', corpo, re.I))
            if anexo == 'II' and 'reducao' not in reg and 'base_pct' in reg:
                reg['reducao'] = round(100 - reg['base_pct'], 2)
            (regras if ncm else sem_ncm).append(reg)
    return regras, sem_ncm, revogados


def main(args):
    todas, sem, rev, versoes = [], [], [], []
    for a in args:
        anexo, arq, ver = a.split(':', 2)
        with open(arq, encoding='utf-8', errors='replace') as fh:
            r, s, v = gerar(anexo, fh.read())
        todas += r
        sem += [{'anexo': x['anexo'], 'parte': x['parte'], 'item': x['item'], 'desc': x['desc'], 'ate': x['ate']} for x in s]
        rev += [f'{anexo}:{x}' for x in v]
        versoes.append(f'Anexo {anexo} ({ROMANO.get(anexo, "")}) até o {ver}')
    out = ['# -*- coding: utf-8 -*-',
           '# GERADO por tools/gerar_ricms_benef.py — não editar à mão. Ver a documentação no gerador.',
           '# Fonte: RICMS/RO (Dec. 22.721/2018), textos consolidados da SEFIN-RO. Revogados e redações anteriores fora.',
           f'VERSAO = {json.dumps(" · ".join(versoes), ensure_ascii=False)}',
           'CARREGADO = True',
           'REGRAS = ' + pprint.pformat(todas, width=160, sort_dicts=False),
           '# itens sem NCM no texto (a lei descreve o produto pelo nome): só consulta, não classificam produto',
           'SEM_NCM = ' + pprint.pformat(sem, width=160, sort_dicts=False),
           'REVOGADOS = ' + json.dumps(rev, ensure_ascii=False)]
    sys.stdout.write('\n'.join(out) + '\n')


if __name__ == '__main__':
    main(sys.argv[1:])
