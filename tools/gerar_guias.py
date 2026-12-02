#!/usr/bin/env python3
"""Gera os dados dos Guias de Consulta do FiscoCont+ (renderer/guias/*.json).

Fontes (tools/fontes_guias/):
  • cfop_oficial.json  — Tabela de CFOP do Portal Nacional da NF-e (Informe Técnico 2023.002, versão de 04/09/2026):
                          619 códigos com título, nota explicativa oficial e indicadores. Conferida por amostragem com o
                          Anexo IV do RCTE-GO (Decreto 10.697/2025), que reproduz a tabela do Convênio s/nº de 1970.
  • grupos.json         — títulos dos grupos (1.100, 5.400…), do mesmo anexo oficial.
  • expl_e.py / expl_s.py — explicações do FiscoCont+ (palavras simples, quando usar/não usar, exemplo) por sufixo.
  • rejeicoes_regras.json — regras de validação da NF-e/NFC-e com o código (cStat), a mensagem oficial e a fonte
                          (MOC / Nota Técnica). Origem: pacote esquadro (licença MIT, LICENSE-esquadro.txt).
  • rej_expl.py         — explicações completas das rejeições mais comuns e de todas as ligadas a CFOP.
  • lc214_texto.json    — LC 214/2025 artigo por artigo, texto compilado do Planalto com as alterações da LC 227/2026;
                          o texto riscado (revogado / redação anterior) foi descartado na extração.
Uso: python tools/gerar_guias.py
"""
import json, re, sys, collections
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
FONTES = RAIZ / 'fontes_guias'
DEST = RAIZ.parent / 'renderer' / 'guias'
sys.path.insert(0, str(FONTES))
from expl_e import E  # noqa: E402
from expl_s import S  # noqa: E402
from rej_expl import R  # noqa: E402
from cfop_pratica import pratica, SIGLAS  # noqa: E402

ESPELHO = {'1': '5', '2': '6', '3': '7', '5': '1', '6': '2', '7': '3'}
TIPO = {'1': ('Entrada', 'Dentro do estado'), '2': ('Entrada', 'De outro estado'), '3': ('Entrada', 'Do exterior'),
        '5': ('Saída', 'Dentro do estado'), '6': ('Saída', 'Para outro estado'), '7': ('Saída', 'Para o exterior')}
LUGAR = {
    '{forn}': {'1': 'um fornecedor de Rondônia', '2': 'um fornecedor de outro estado', '3': 'um fornecedor do exterior'},
    '{cli}': {'5': 'um cliente de Rondônia', '6': 'um cliente de outro estado', '7': 'um cliente do exterior'},
    '{alc}': {'1': 'Guajará-Mirim (Área de Livre Comércio, em RO)', '5': 'Guajará-Mirim (Área de Livre Comércio, em RO)',
              '2': 'Manaus (Zona Franca)', '6': 'Manaus (Zona Franca)'},
    '{lfil}': {'1': 'no mesmo estado', '5': 'no mesmo estado', '2': 'em outro estado', '6': 'em outro estado'},
    '{lfeira}': {'1': 'no estado', '5': 'no estado', '2': 'em outro estado', '6': 'em outro estado'},
    '{lrota}': {'5': 'dentro do estado', '6': 'em outro estado'},
}
ORIGEM_ALT = {
    '1': [('2', 'Fornecedor de outro estado'), ('3', 'Mercadoria vinda do exterior')],
    '2': [('1', 'Fornecedor do seu estado'), ('3', 'Mercadoria vinda do exterior')],
    '3': [('1', 'Fornecedor do seu estado'), ('2', 'Fornecedor de outro estado')],
    '5': [('6', 'Cliente em outro estado'), ('7', 'Cliente no exterior')],
    '6': [('5', 'Cliente no seu estado'), ('7', 'Cliente no exterior')],
    '7': [('5', 'Cliente no seu estado'), ('6', 'Cliente em outro estado')],
}


def fmt(c):
    return f'{c[0]}.{c[1:]}'


def troca(txt, o):
    txt = txt.replace('{o}', o).replace('{c}', ESPELHO[o])
    for k, m in LUGAR.items():
        if k in txt:
            txt = txt.replace(k, m.get(o, m.get(next(iter(m)))))
    return txt


def cfop():
    of = json.loads((FONTES / 'cfop_oficial.json').read_text(encoding='utf8'))
    grupos = json.loads((FONTES / 'grupos.json').read_text(encoding='utf8'))
    cita = {k: sorted({x.replace('.', '') for x in re.findall(r'\b([1-35-7]\.\d{3})\b', v['nota'])} - {k}) for k, v in of.items()}
    citado_por = collections.defaultdict(set)
    for k, cs in cita.items():
        for c in cs:
            citado_por[c].add(k)
    out = []
    for k in sorted(of):
        v = of[k]
        o, suf = k[0], k[1:]
        d = (E if o in '123' else S)[suf]
        g = k[0] + k[1] + ('50' if int(k[2:]) >= 50 else '00')
        nao = []
        for sit, cod in d[2]:
            cods = [x.strip() for x in troca(cod, o).split('/')]
            cods = [x for x in cods if x.replace('.', '') in of]
            if cods:
                nao.append([sit, cods])
        for p, rot in ORIGEM_ALT[o]:
            if p + suf in of:
                nao.append([rot, [fmt(p + suf)]])
        rel = []
        nos_textos = [x.replace('.', '') for x in re.findall(r'\b([1-35-7]\.\d{3})\b', ' '.join([troca(d[0], o), troca(d[3], o)] + [troca(x, o) for x in d[1]]))]
        for c in list(cita[k]) + sorted(citado_por[k]) + nos_textos + [p + suf for p in '123567' if p != o and p + suf in of]:
            if c in of and c != k and fmt(c) not in rel:
                rel.append(fmt(c))
        out.append({'c': fmt(k), 'tit': v['tit'], 'nota': v['nota'], 'tipo': TIPO[o][0], 'onde': TIPO[o][1],
                    'grupo': fmt(g), 'grupoNome': grupos.get(g, '').capitalize(),
                    'ind': [n for n in ('devol', 'retor', 'anula', 'remes', 'comb', 'comunica', 'transp') if v.get(n)],
                    'ibscbs': bool(v.get('exc_ibscbs')),
                    's': troca(d[0], o), 'u': [troca(x, o) for x in d[1]], 'n': nao, 'e': troca(d[3], o), 'rel': rel[:8]})
        out[-1]['p'] = pratica(k)
        todo = ' '.join([out[-1]['s'], out[-1]['e'], v['tit']] + out[-1]['u'] + out[-1]['p'] + [x[0] for x in nao])
        out[-1]['gl'] = [[sg, SIGLAS[sg]] for sg in SIGLAS if re.search(r'(?<![\w-])' + re.escape(sg) + r'(?![\w-])', todo)]
    return out


CONFUNDEM = [
    {'t': '5.102 × 5.403 × 5.405', 's': 'Três vendas internas de mercadoria comprada para revender: o que muda é o ST.',
     'c': [['5.102', 'Mercadoria <u>sem</u> ST. ICMS normal na nota (CST 00, 20…).'], ['5.403', 'Com ST e <u>você retém</u> o ICMS-ST na venda (substituto). CST 10.'], ['5.405', 'Com ST e o ICMS-ST <u>já veio retido</u> na compra (substituído). CST 60.']],
     'k': '<b>Pergunta-chave:</b> a mercadoria tem ST? Se tem, quem paga o ST nesta venda: eu (5.403) ou já foi pago antes (5.405)?'},
    {'t': '5.202 × 5.411', 's': 'Devolução de compra para revenda.', 'c': [['5.202', 'A compra devolvida <u>não</u> tinha ST.'], ['5.411', 'A compra devolvida <u>tinha</u> ST.']],
     'k': '<b>Regra:</b> a devolução acompanha a compra (1.102 → 5.202 · 1.403 → 5.411).'},
    {'t': '1.102 × 1.403 × 1.556', 's': 'Compras dentro do estado: o destino da mercadoria decide.',
     'c': [['1.102', 'Para <u>revender</u>, sem ST.'], ['1.403', 'Para <u>revender</u>, com ST.'], ['1.556', 'Para <u>uso e consumo</u> da empresa.']],
     'k': '<b>Pergunta-chave:</b> vou revender, industrializar, consumir ou imobilizar?'},
    {'t': '1.556 × 1.551', 's': 'Material de consumo ou bem do ativo?', 'c': [['1.556', 'Consumido no dia a dia (limpeza, escritório).'], ['1.551', 'Bem durável usado na atividade (máquina, veículo, móveis).']],
     'k': '<b>Dica:</b> se vai durar mais de um ano e é usado na atividade, é ativo (1.551) e o crédito de ICMS vai para o CIAP (1.604).'},
    {'t': '5.102 × 6.102 × 6.108', 's': 'Venda de mercadoria de terceiros: onde está o cliente e se ele é contribuinte.',
     'c': [['5.102', 'Cliente no <u>seu estado</u>.'], ['6.102', 'Cliente em <u>outro estado</u>, contribuinte do ICMS.'], ['6.108', 'Cliente em <u>outro estado</u>, <u>não contribuinte</u> (gera DIFAL).']],
     'k': '<b>Pergunta-chave:</b> o cliente de outro estado tem IE ativa?'},
    {'t': '5.910 × 5.911 × 5.949', 's': 'Saídas sem cobrança.', 'c': [['5.910', 'Bonificação, doação ou brinde.'], ['5.911', 'Amostra grátis.'], ['5.949', 'Outras saídas sem código próprio.']],
     'k': '<b>Regra:</b> o 5.949 só quando nenhum código específico descrever a operação.'},
    {'t': '5.915 × 5.916', 's': 'Conserto: quem manda e quem devolve.', 'c': [['5.915', 'Você <u>envia</u> o seu bem para consertar.'], ['5.916', 'Você é a oficina e <u>devolve</u> o bem do cliente consertado.']],
     'k': '<b>Espelho:</b> 5.915 → 1.915 na oficina · 5.916 → 1.916 no dono do bem.'},
    {'t': '5.905 × 5.906 × 5.907', 's': 'Depósito fechado e armazém geral.', 'c': [['5.905', 'O dono <u>envia</u> para guardar.'], ['5.906', 'O depositário <u>devolve</u> fisicamente.'], ['5.907', 'Retorno <u>simbólico</u>: a mercadoria saiu do depósito para outro destino.']],
     'k': '<b>Dica:</b> venda direto do armazém = venda do dono (5.106) + retorno simbólico (5.907) + remessa por conta e ordem (5.923) do armazém.'},
    {'t': '5.656 × 5.655 × 6.667', 's': 'Combustíveis de terceiros.', 'c': [['5.655', 'Venda para <u>revendedor</u> (ex.: outro posto).'], ['5.656', 'Venda para <u>consumidor final</u> no estado.'], ['6.667', 'Venda para <u>consumidor final de outro estado</u>.']],
     'k': '<b>Pergunta-chave:</b> o cliente vai revender ou consumir?'},
]

# ----------------------------------------------------------------------------------------- rejeições
CATS = [
    ('CFOP', r'\bCFOP\b'),
    ('Reforma Tributária (IBS, CBS e IS)', r'\bIBS\b|\bCBS\b|\bIS\b|Imposto Seletivo|cClassTrib|gIBS|gCBS|Split|crédito presumido'),
    ('ICMS, ST e DIFAL', r'ICMS|\bST\b|substitui|FCP|DIFAL|UF de destino|CST|CSOSN|desonera|diferimento'),
    ('Assinatura e certificado', r'[Cc]ertificado|[Aa]ssinatura|Digest|C14N'),
    ('Chave, número e duplicidade', r'[Cc]have de [Aa]cesso|Duplicidade|[Nn]umera|inutiliz|\bnNF\b|[Ss]érie'),
    ('Datas e prazos', r'[Dd]ata|prazo|atrasad|posterior|futuro|dhEmi|dhSaiEnt'),
    ('Emitente', r'[Ee]mitente|[Ee]missor'),
    ('Destinatário', r'[Dd]estinat|[Rr]etirada|[Ee]ntrega'),
    ('Produto (NCM, GTIN, CEST, unidade)', r'NCM|GTIN|EAN|CEST|[Uu]nidade|[Pp]roduto|item|EXTIPI|ANP|[Cc]ombust'),
    ('IPI, II, PIS, COFINS e ISSQN', r'\bIPI\b|\bII\b|PIS|COFINS|ISSQN|ISS\b'),
    ('Totais e valores', r'[Tt]otal|[Vv]alor|somat|vNF|vProd|desconto'),
    ('Pagamento e cobrança', r'[Pp]agamento|tPag|[Cc]obran|[Dd]uplicata|[Ff]atura|cartão|[Ii]ntermedia'),
    ('Transporte', r'[Tt]ransport|[Vv]eículo|[Rr]eboque|[Pp]laca|RNTC|[Vv]olume'),
    ('Documento referenciado', r'[Rr]eferenciad|NFref|devolução'),
    ('NFC-e e QR Code', r'NFC-e|QR|CSC|consumidor'),
    ('Exportação e importação', r'[Ee]xporta|[Ii]mporta|\bDI\b|DUIMP|[Ee]xterior|ZFM|SUFRAMA'),
    ('Cadastro e situação na SEFAZ', r'[Ii]rregular|cadastrad|habilitad|credenciad|[Ii]nscrição|\bIE\b|Denegad'),
    ('Estrutura do arquivo (schema)', r'[Ss]chema|XML|[Ll]ote|versão|namespace|[Tt]amanho|caracter'),
]


def cat(m):
    for nome, rx in CATS:
        if re.search(rx, m):
            return nome
    return 'Outras regras'


def orientacao(m):
    ml = m.lower()
    if 'duplicidade' in ml:
        return (['A nota (ou o número) já foi usada antes.'], ['Consulte a chave ou o número na SEFAZ antes de reenviar.', 'Se já está autorizada, baixe o XML com o protocolo; se for outra nota, use novo número.'])
    if 'denegad' in ml:
        return (['Situação cadastral irregular na SEFAZ.'], ['Regularize o cadastro; a nota denegada não pode ser usada nem cancelada.'])
    if re.search(r'não informad|obrigatóri|ausência|sem informar|não preenchid', ml):
        return (['Um campo exigido para esta operação ficou vazio.'], ['Preencha no emissor o campo indicado na mensagem e transmita de novo.'])
    if re.search(r'difere|divergente|não confere|incompatível|não corresponde|diferente', ml):
        return (['Dois campos da nota não combinam entre si (valor, código ou cadastro).'], ['Compare os campos citados na mensagem e corrija o que estiver errado; nos totais, deixe o emissor recalcular.'])
    if re.search(r'inválid|inexistente|não permitid|não aceit|indevid|vedad', ml):
        return (['O conteúdo do campo não é aceito pela regra (código, formato ou situação).'], ['Corrija o campo apontado conforme a tabela oficial ou a regra da mensagem.'])
    if re.search(r'não cadastrad|não habilitad|não credenciad|irregular|baixad|suspens', ml):
        return (['Problema no cadastro do emitente ou do destinatário na SEFAZ.'], ['Confira a inscrição e a situação cadastral (CCC/SINTEGRA) e corrija o cadastro no emissor.'])
    if re.search(r'data|prazo|atras|futur|posterior|anterior', ml):
        return (['A data informada está fora do permitido.'], ['Confira a data e o horário do emissor (fuso) e os prazos da operação.'])
    if re.search(r'schema|xml|lote|versão|namespace', ml):
        return (['O arquivo não segue o leiaute oficial.'], ['Atualize o emissor para o leiaute vigente e confira o campo apontado.'])
    if re.search(r'certificado|assinatura', ml):
        return (['Problema no certificado digital ou na assinatura.'], ['Confira o certificado (validade, CNPJ) e assine de novo, sem editar o XML depois.'])
    return (['A nota não cumpre a regra de validação indicada.'], ['Leia a regra e o campo na mensagem, corrija no emissor e transmita de novo.'])


def rejeicoes():
    regras = json.loads((FONTES / 'rejeicoes_regras.json').read_text(encoding='utf8'))
    por = collections.OrderedDict()
    for rid, v in regras.items():
        p = por.setdefault(v['cStat'], {'cod': v['cStat'], 'msg': v['mensagem'], 'efeito': v.get('efeito', 'rejeicao'), 'modelos': set(), 'regras': []})
        p['modelos'].update(v.get('modelos') or [])
        p['regras'].append([rid, v.get('fonte', '')])
    out = []
    for c in sorted(por):
        p = por[c]
        msg = re.sub(r'\s+', ' ', p['msg']).strip()
        msg_lim = re.sub(r'\s*\[[^\]]*\]', '', re.split(r'\s+Observação:', msg)[0]).strip()
        item = {'cod': c, 'msg': msg_lim, 'obs': (msg.split('Observação:', 1)[1].strip() if 'Observação:' in msg else ''),
                'efeito': p['efeito'], 'mod': sorted(p['modelos']), 'regras': p['regras'][:6], 'cat': cat(msg_lim)}
        if c in R:
            sig, causas, corr, evitar = R[c]
            item.update({'sig': sig, 'causas': causas, 'corr': corr, 'evitar': evitar, 'completa': True})
        else:
            causas, corr = orientacao(msg_lim)
            item.update({'causas': causas, 'corr': corr})
        out.append(item)
    return out


# ----------------------------------------------------------------------------------------- LC 214/2025
ITALICOS = ['split payment', 'caput', 'in natura', 'de minimis', 'cashback', 'marketplace', 'leasing', 'software', 'royalties',
            'drawback', 'trust', 'hedge', 'swap', 'factoring', 'offshore', 'payback', 'fintech', 'gift card', 'voucher', 'free shop', 'duty free']


COLADOS = [  # palavras em itálico que o PDF do Planalto entrega sem espaço
    (r'innatura', ' in natura '), (r'percapita', ' per capita '), (r'familyoffice', 'family office'),
    (r'splitpayment', ' split payment '), (r'advalorem', ' ad valorem '), (r'fantasysport', ' fantasy sport '),
    (r'decujus', ' de cujus '), (r'\(adrem\)', '(ad rem)'),
]


def desgruda(t):
    for a, b in COLADOS:
        t = re.sub(a, b, t)
    t = re.sub(r' +([,.;:)])', r'\1', t).replace('( ', '(')
    for w in ITALICOS:
        t = re.sub(r'(?i)\b(' + re.escape(w) + r')(?=[a-zà-úç])', r'\1 ', t)
        t = re.sub(r'(?i)(?<=[a-zà-úç])(' + re.escape(w) + r')\b', r' \1', t)
    return re.sub(r'\s{2,}', ' ', t)


def lc214():
    arts = json.loads((FONTES / 'lc214_texto.json').read_text(encoding='utf8'))
    citado = collections.defaultdict(set)
    for a in arts:
        for r in a.get('refs', []):
            citado[r].add(a['n'])
    expl = {}
    import importlib.util
    for arq in sorted((FONTES / 'lc214_x').glob('b*.py')):   # explicações por lote: X = {'Art. N': {...}}
        spec = importlib.util.spec_from_file_location(arq.stem, arq)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        expl.update(mod.X)
    out = []
    for a in arts:
        ctx = [v for k, v in a['ctx'].items() if v]
        it = {'n': a['n'], 'nome': a['nome'], 'ctx': ctx, 'caput': desgruda(a.get('caput', '')),
              'p': [[x['tipo'], x['rot'], desgruda(x['txt']), 1 if x.get('marcas') and any('227' in m for m in x['marcas']) else 0] for x in a.get('partes', [])],
              'lc227': bool(any('227' in m for m in a.get('marcas', [])) or any(any('227' in m for m in x.get('marcas', [])) for x in a.get('partes', []))),
              'refs': a.get('refs', []), 'citadoPor': sorted(citado.get(a['n'], set()) - {a['n']})[:12], 'anexos': a.get('anexos', []),
              'rev': bool(a.get('revogado')), 'vet': bool(a.get('vetado'))}
        if a['nome'] in expl:
            it['x'] = expl[a['nome']]
        out.append(it)
    return out


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    c = cfop()
    (DEST / 'cfop.json').write_text(json.dumps({'versao': 'Tabela de CFOP · Portal NF-e · IT 2023.002 (04/09/2026)', 'cfop': c, 'confundem': CONFUNDEM}, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
    r = rejeicoes()
    (DEST / 'rejeicoes.json').write_text(json.dumps({'versao': 'Regras de validação NF-e/NFC-e (MOC 7.0 e Notas Técnicas até 2026)', 'rej': r}, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
    lc = lc214()
    (DEST / 'lc214.json').write_text(json.dumps({'versao': 'LC 214/2025 · texto compilado com as alterações da LC 227/2026', 'arts': lc}, ensure_ascii=False, separators=(',', ':')), encoding='utf8')
    print(f'CFOP {len(c)} · rejeições {len(r)} ({sum(1 for x in r if x.get("completa"))} completas) · LC 214: {len(lc)} artigos ({sum(1 for x in lc if x.get("x"))} explicados)')


if __name__ == '__main__':
    main()
