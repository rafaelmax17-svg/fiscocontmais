# -*- coding: utf-8 -*-
"""NCM × descrição do produto: regras por família de produto (Auditoria Tributária do SPED).

Cada família reconhece o produto pelo COMEÇO da descrição (como os cadastros de loja escrevem: "SH ", "DES AE ", "BISC ") e diz
em quais posições da NCM ele pode estar. Só há apontamento quando o NCM do cadastro está fora de todas elas: na dúvida, não aponta.
Produto que nenhuma família reconhece não recebe apontamento de NCM (a não ser NCM vazio ou inexistente na tabela oficial).
"""
import re
import unicodedata

# macrogrupo do capítulo: quando a descrição é de um e o NCM é de outro, o item da nota deve ter entrado no código errado
def macro(ncm):
    c = int(ncm[:2]) if ncm[:2].isdigit() else 0
    if c == 0:
        return ''
    if c <= 22:
        return 'alimento'
    if c in (33, 34) or ncm[:4] in ('9603', '9619', '3808', '3809', '5601', '8212'):
        return 'higiene e limpeza'
    return 'outro'


# nome curto do que o NCM atual representa, para a explicação ficar clara
NOMES = {'0207': 'carne de aves', '0403': 'iogurte', '0406': 'queijo', '0407': 'ovos', '0706': 'raízes (cenoura, beterraba, rabanete)', '0801': 'coco e castanhas',
         '0803': 'banana in natura', '1102': 'farinha de cereais', '1701': 'açúcar', '1704': 'balas e doces', '1806': 'chocolate', '1901': 'preparações de farinha ou leite',
         '1902': 'massas', '1905': 'pães e biscoitos', '2002': 'tomate preparado', '2005': 'conservas', '2007': 'doces e geleias de fruta', '2008': 'frutas e amendoim preparados',
         '2103': 'molhos e temperos', '2106': 'preparações alimentícias', '2202': 'bebidas não alcoólicas', '2203': 'cerveja', '2710': 'óleo de petróleo', '2847': 'água oxigenada',
         '3303': 'perfume', '3304': 'maquiagem e esmalte', '33051000': 'xampu', '3305': 'produto para cabelo', '3306': 'higiene bucal', '3307': 'desodorante e produtos de barbear',
         '3401': 'sabonete e sabão', '340231': 'matéria-prima química', '3402': 'detergente e limpador', '3405': 'polidor e lustra-móveis', '3506': 'cola', '3808': 'desinfetante e inseticida',
         '3809': 'amaciante', '3917': 'tubos e mangueiras', '3919': 'fita adesiva', '3923': 'embalagem plástica', '392329': 'saco de outros plásticos', '3924': 'utensílio de plástico',
         '4818': 'papel higiênico e lenços', '4820': 'artigo de papelaria', '7607': 'folha de alumínio', '760720': 'alumínio com suporte', '8201': 'ferramenta agrícola', '8211': 'facas',
         '8212': 'barbeador', '8443': 'peça de impressora', '96032': 'escova de dentes', '9603': 'vassouras e escovas', '9619': 'absorventes e fraldas'}


def nome_ncm(ncm):
    for t in (8, 6, 5, 4):
        if ncm[:t] in NOMES:
            return NOMES[ncm[:t]]
    return ''


def limpa(d):
    d = unicodedata.normalize('NFD', (d or '').upper())
    d = ''.join(c for c in d if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', re.sub(r"[^A-Z0-9%/,.+&-]+", ' ', d)).strip()


F = []


def _f(nome, regex, aceita, sug, nao=''):
    """nome da família, regex no começo da descrição, prefixos aceitos, NCM indicado ('' = depende do produto), regex que exclui."""
    F.append((nome, re.compile(r'^(?:' + regex + r')'), tuple(aceita.split()), sug, re.compile(nao) if nao else None))


NAT = r'CONGELAD|CHIPS|DESIDRAT|CONSERVA|POLPA|SUCO|PICLES|EMPANAD|PALHA|DOCE DE|MUDA|SEMENTE|BALA|AROMA|ESSENCIA|\bSAB\b|TEMPERO|MOLHO|EM PO\b|PASSA|SECA|FRITA|REFRIG|IOG|FARINHA|CHA\b|GELEIA|SORV|LATA|VIDRO'
KG = r'(?=.*\b(KG|UND?|UNID|BDJ|MACO|CX|PCT|SC)\b)'

# ---------------------------------------------------------------- hortifruti in natura
for _n, _r, _a, _s in [
        ('Abacaxi', 'ABACAXI', '0804', '08043000'), ('Manga', 'MANGA ', '0804', '08045020'), ('Abacate', 'ABACATE', '0804', '08044000'),
        ('Goiaba', 'GOIABA ', '0804', '08045010'), ('Maracujá', 'MARACUJA', '0810', '08109015'), ('Pitaya', 'PITA[YI]A', '0810', '08109016'),
        ('Mamão', 'MAMAO', '0807', '08072000'), ('Melancia', 'MELANCIA', '0807', '08071100'), ('Melão', 'MELAO', '0807', '08071900'),
        ('Maçã', 'MACA ', '0808', '08081000'), ('Pera', 'PERA ', '0808', '08083000'), ('Uva', 'UVA ', '0806', '08061000'),
        ('Laranja', 'LARANJA', '0805', '08051000'), ('Limão', 'LIMAO', '0805', '08055000'), ('Tangerina', 'TANGERINA|MEXERICA|PONCA', '0805', '08052100'),
        ('Banana comum', 'BANANA (PRATA|MACA|NANICA|CATURRA|OURO)', '080390', '08039000'), ('Banana-da-terra', 'BANANA (DA )?(TERRA|FRITAR|COMPRIDA)', '08031', '08031000'),
        ('Tomate', 'TOMATE (KG|ITALIANO|SALADA|LONGA|CEREJA|CARMEM)', '0702', '07020000'), ('Cebola', 'CEBOLA (KG|ROXA|BRANCA|NAC|ARG|CX|SC)', '0703', '07031019'),
        ('Alho', 'ALHO (KG|NAC|CHINES|ARG|ROXO|BRANCO)', '0703', '07032090'), ('Batata', 'BATAT(A|INHA) (KG|INGLESA|LAVADA|ASTERIX|MONALISA)|BATATINHA', '0701', '07019000'),
        ('Batata-doce', 'BATATA DOCE', '071420', '07142000'), ('Cenoura', 'CENOURA', '0706', '07061000'), ('Beterraba', 'BETERRABA', '0706', '07069000'), ('Rabanete', 'RABANETE', '0706', '07069000'),
        ('Repolho', 'REPOLHO', '0704', '07049000'), ('Couve-flor/brócolis', 'COUVE FLOR|BROCOLIS', '0704', '07041000'), ('Pepino', 'PEPINO', '0707', '07070000'),
        ('Pimentão/pimenta', r'PIMENTAO|PIMENTA (DE CHEIRO|ARDIDA|DOCE|DEDO|MALAGUETA|BIQUINHO)', '070960', '07096000'), ('Abóbora', 'ABOBORA|MORANGA|CABOTIA', '070993', '07099300'),
        ('Quiabo', 'QUIABO', '070999', '07099990'), ('Jiló', 'JILO', '070999', '07099990'), ('Maxixe', 'MAXIXE', '070999', '07099990'), ('Chuchu', 'CHUCHU', '070999', '07099990'),
        ('Berinjela', 'BERINJELA', '070930', '07093000'), ('Hortaliças', 'HORTALICA|VERDURA', '0704 0705 0709', '07099990'), ('Milho-verde in natura', 'MILHO VERDE (KG|UND?|BDJ|ESPIGA)', '070999', '07099919'),
        ('Mandioca', 'MANDIOCA|MACAXEIRA|AIPIM', '071410', '07141000'), ('Coco seco', 'COCO SECO', '0801', '08011200'), ('Inhame/cará', 'INHAME|CARA ', '0714', '07143000')]:
    _f(_n, _r, _a, _s, NAT.replace('SECA|', '') + (r'|SECO RAL' if _n == 'Coco seco' else '') + r'|(?<!\d)\d+ ?(G|GR|ML)\b' * (_n not in ('Uva',)))

# ---------------------------------------------------------------- alimentos e bebidas
_f('Ovo de galinha', r'OVOS?\b', '040721 040711', '04072100', r'CODORNA|PASCOA|CHOC|PASTO|EM PO|LIQUIDO|AMENDOIM|PATA')
_f('Queijo muçarela', r'QUEIJO (MUSS?ARELA|MUC?ZARELA|MUCARELA)|MUSS?ARELA|MUCARELA', '0406', '04061010')
_f('Queijo coalho', r'QUEIJO COALHO', '0406', '04061090')
_f('Queijo provolone', r'QUEIJO PROVOLONE|PROVOLONE', '0406', '04069020')
_f('Queijo', r'QUEIJO |REQUEIJAO', '0406 2106', '', r'PAO|BISC|SALG')
_f('Iogurte ou bebida láctea', r'IOG(URTE)? ', '0403 220299 040610 1901', '04032000')
_f('Manteiga', r'MANTEIGA ', '0405', '04051000', r'CACAU|KARITE|AMENDOIM|BISC|GARRAFA|CORPO|CREM|DE PORCO')
_f('Margarina', r'MARG(ARINA)? ', '1517', '15171000')
_f('Tambaqui fresco', r'(PEIXE )?TAMBAQUI', '0302 0303 0304', '03028944')
_f('Pintado fresco', r'(PEIXE )?(DE COURO )?(PINTADO|SURUBIM)|PEIXE DE COURO', '0302 0303 0304', '03028933')
_f('Feijão', r'FEIJAO ', '0713 0708', '07133399', r'FEIJOADA|TROPEIRO|PRONTO|COZIDO|LATA|CALDO|DE CORDA|CAUPI|FRADINHO')
_f('Feijão de corda', r'FEIJAO (DE CORDA|CAUPI|FRADINHO)', '0713 0708', '07133590')
_f('Arroz', r'ARROZ ', '1006', '10063021', r'DOCE|PRONTO|BISC|LEITE|INTEGRAL COZ|FARINHA|NUTRI|TEMP|CARRET')
_f('Fubá/farinha de milho', r'FUBA |FARINHA (DE )?MILHO', '1102 1103', '11022000')
_f('Flocos de milho', r'FLOCOS (DE )?MILHO', '1104 1904', '11041900')
_f('Farinha de mandioca', r'FARINHA (DE )?MANDIOCA', '1106', '11062000')
_f('Farinha de rosca', r'FARINHA (DE )?ROSCA', '1905', '19059090')
_f('Farinha de trigo', r'FARINHA (DE )?TRIGO', '1101', '11010010', r'INTEGRAL|FARELO')
_f('Açúcar mascavo ou rapadura', r'ACUCAR MASCAVO|RAPADURA', '1701', '17011300')
_f('Melado', r'MELADO', '1702 1703', '17029000')
_f('Açúcar', r'ACUCAR ', '1701', '17019900', r'MASCAVO|CONFEIT|VANILLA|BAUNILHA')
_f('Bala de fruta', r'(DOCE )?BALA ', '1704 1806 2106', '17049020', r'BISC')
_f('Goma de mascar', r'CHICLE|TRIDENT', '1704 210690', '17041000')
_f('Cocada', r'(DOCE )?COCADA', '1704 2008', '17049090')
_f('Paçoca', r'(DOCE )?PACOCA', '1704 2008', '20081100')
_f('Doce de leite', r'DOCE (DE )?LEITE|DOCE DE LEITE', '19019020', '19019020')
_f('Canudinho recheado', r'CANUDINHO', '1905', '19059090', r'PLAST|PAPEL|REFRIG|DESC')
_f('Goiabada', r'GOIABADA', '2007', '20079990')
_f('Chocolate', r'CHOC(OLATE)? |BOMBOM', '1806 1704', '18063210', r'BISC|BOLO|LEITE EM')
_f('Banana chips', r'BANAN(A|INHA) CHIPS', '2008', '20089900')
_f('Pão de queijo', r'PAO (DE )?QUEIJO', '1901 1905', '19012010')
_f('Pão de forma', r'PAO .*\bFORMA\b', '1905901', '19059010')
_f('Pão', r'PAO (?!DE QUEIJO)', '190590 190510', '19059090', r'\bPAO DE LO\b|DOCE DE MEL|MISTURA|MIST ')
_f('Biscoito', r'BISC(OITO)?S? |BOLACHA|ROSQUINHA|COOKIES?|(BISC |SNACK )?PIT STOP', '1905', '19053100')
_f('Macarrão', r'MAC(ARRAO)? |MASSA (ESPAG|PASTEL|LASANHA)|NISSIN|MIOJO', '1902 2104', '19021900', r'MACA')
_f('Mistura para bolo', r'MIST(URA)? (P )?(PARA )?BOLO', '1901', '19012090')
_f('Molho de tomate', r'MOLHO (DE )?TOM(ATE)?\b|MOLHO REFOGADO', '2103 2002', '21032010')
_f('Molho', r'MOLHO ', '2103 2002', '21039091', r'^MOLHO (DE )?TOM(ATE)?\b|REFOGADO')
_f('Extrato de tomate', r'EXTRATO (DE )?TOM(ATE)?', '2002', '20029000')
_f('Tomate triturado', r'TOMATE (TRITURADO|PASSATA)|PASSATA', '200290 2103', '20029000')
_f('Catchup, maionese ou mostarda', r'CATCHUP|KETCHUP|MAIONESE|MOSTARDA ', '2103', '21032010')
_f('Tempero', r'TEMPE?R?O? |TEMP |SAZON|COLORAU|CHIMICHURRI', '2103 0910 1212 1404 0904', '21039021', r'TEMPERA?DO|TEMPERADA|VIDRO')
_f('Caldo', r'CALDO ', '2104 2103', '21041011', r'CANA|SACO')
_f('Azeitona em conserva', r'AZEITONA', '2005 0711', '20057000')
_f('Milho em conserva', r'MILHO (VERDE|CONSERVA|EM CONSERVA).*(\d ?G|LT|SACH|VD|LATA|CONSERVA)', '20058', '20058000', r'\bE ERVILHA|ERVILHA')
_f('Pimenta em conserva', r'PIMENTA .*CONS', '2001 2005 2103', '20019000')
_f('Palmito', r'PALMITO', '200891 0709', '20089100')
_f('Amendoim preparado', r'AMENDOIM (JAP|TORRAD|CROC|SALG|JAZ)', '2008', '20081100')
_f('Refresco em pó', r'REF(R|RESCO)? .*\b(TANG|MID|PROMIX|PO)\b', '2106 1701', '21069010')
_f('Refrigerante', r'REFRIG(ERANTE)? ', '2202', '22021000')
_f('Néctar de fruta', r'(SUCO .*)?NECTAR ', '220299 2009', '22029900')
_f('Água mineral', r'AGUA MINERAL', '2201', '22011000', r'SABOR|SAIS')
_f('Cerveja sem álcool', r'CERV(EJA)? .*\b(ZERO|SEM ALCOOL|S/ALCOOL|CERO)\b', '220291', '22029100')
_f('Cerveja', r'CERV(EJA)? ', '2203 220291', '22030000', r'ZERO|SEM ALC|S/ALC|CERO')
_f('Café torrado', r'CAFE ', '0901 2101', '09012100', r'SOLUV|NESCAFE|CAPS|FILTRO|COADOR|BISC|C/ LEITE|COM LEITE|CAPPU|XIC')
_f('Café solúvel', r'NESCAFE|CAFE .*SOLUV', '2101', '21011110')
_f('Óleo de soja', r'OLEO (DE )?SOJA', '1507', '15079011')
_f('Azeite', r'AZEITE (DE )?(OLIVA|ANDORINHA|GALLO)', '1509 1510', '15092000')
_f('Leite UHT', r'LEITE .*\b(INTEGRAL|DESNATADO|SEMI)\b.*\b1 ?L', '0401', '04012010', r'\bPO\b|SOJA|COCO|FERM|COND')
_f('Leite condensado', r'LEITE COND', '0402', '04029900')
_f('Leite em pó', r'LEITE (EM )?PO ', '0402 1901', '04022110')
_f('Embutido', r'MORT(ADELA)? |LING(UICA)? |SALSICHA |SALAME ', '1601', '16010000')
_f('Sorvete', r'SORV(ETE)? |PICOLE', '2105', '21050010')
_f('Sal', r'SAL (REFINADO|MARINHO|MOIDO|GROSSO|CHURRASCO|LEBRE|CISNE)', '2501 2103', '25010020')
_f('Adubo orgânico', r'ADUBO ORGANICO|ESTERCO', '3101', '31010000')

# ---------------------------------------------------------------- higiene, limpeza e utilidades
_f('Condicionador', r'COND(ICIONADOR)? ', '330590', '33059000', r'AR |ELETR')
_f('Xampu', r'SH(AMP(OO|U)?)?[ .]', '3305', '33051000')
_f('Creme de pentear ou tintura', r'CR(EME)? PENTEAR|TINT(URA)? ', '3305', '33059000')
_f('Esmalte', r'ESM(ALTE)? ', '3304', '33043000', r'SINT|TINTA|LT|GALAO|SPRAY')
_f('Desodorante corporal', r'DES (AE|AERO|CR|ROLL|DOVE|NIVEA|REXONA|AXE)|DESODORANTE', '3307', '33072010', r'AMBIENTE|SANIT')
_f('Creme dental', r'CR(EME)? DENTAL', '330610', '33061000')
_f('Escova de dentes', r'ESC(OVA)? (DENTAL|ORAL|DE DENTE)', '96032', '96032100')
_f('Fio dental', r'FIO DENTAL', '330620', '33062000')
_f('Sabonete', r'SAB(ONETE)? (?!PO|EM PO|BARRA|PASTA)', '3401', '34011190')
_f('Sabão em pó', r'SAB(AO)? (EM )?PO ', '3402 3401', '34025000')
_f('Detergente', r'DETERG', '3402', '34025000')
_f('Limpa-alumínio', r'LIMPA ALUMINIO', '34025 34024 34029 3405', '34025000')
_f('Amaciante', r'AMAC(IANTE)? ', '3809 3402', '38099190', r'CARNE')
_f('Água sanitária', r'AGUA SANITARIA', '2828 3808', '28289011')
_f('Soda cáustica', r'SODA CAUSTICA', '2815', '28151100')
_f('Lustra-móveis', r'OLEO (DE )?PEROBA|LUSTRA MOVE', '3405', '34052000')
_f('Papel higiênico', r'PAP(EL)? HIG', '481810', '48181000')
_f('Papel-toalha', r'PAP(EL)? TOALHA', '481820', '48182000')
_f('Guardanapo', r'GUARDANAPO', '481830', '48183000', r'TECIDO|PANO')
_f('Papel-alumínio', r'PAP(EL)? ALUMINIO', '76071', '76071190')
_f('Absorvente', r'ABS(ORVENTE)? ', '9619', '96190000')
_f('Fralda', r'FRALDA ', '9619', '96190000', r'PANO|TECIDO')
_f('Aparelho de barbear', r'AP(ARELHO)? (DE )?(BARB|PRESTO)|PRESTOBARBA', '8212', '82121020', r'ELETR')
_f('Hastes flexíveis', r'COTONETE|HASTES? FLEX', '560121', '56012190')
_f('Faca de cozinha', r'FACA .*(PEIX|COZ|ACO|INOX|PAO|CHURR)', '8211 8215', '82119210', r'ELETR|SERRA|ROCAD')
_f('Sacola de polietileno', r'SACOLA PE(MD|AD|BD)', '392321', '39232190')
_f('Copo, prato ou talher descartável', r'(COPO|PRATO|COLHER|GARFO|FACA) DESC', '3924 4823', '39241000')
_f('Fita adesiva', r'FITA (DUPLA|ADES|CREPE|ISOLANTE|TRANSP)', '3919 4811 5906', '39191090')
_f('Fita de impressão (ribbon)', r'RIBB?ON', '9612', '96121000')
_f('Vassoura ou rodo', r'VASSOURA|RODO ', '9603', '96039000', r'RODOV|ELETR|RODOFAR')
_f('Pilha', r'PILHA ', '8506 8507', '85061019')


def familia(desc):
    """(nome, prefixos aceitos, NCM indicado) da primeira família que reconhece a descrição; None se nenhuma."""
    d = limpa(desc)
    for nome, rx, ac, sug, nao in F:
        if rx.search(d) and not (nao and nao.search(d)):
            return nome, ac, sug
    return None




def conferir(desc, ncm, tabela=None):
    """-> {'ok', 'sug', 'motivo', 'trocado'}; tabela = {ncm8: descrição} oficial (opcional)."""
    n = re.sub(r'\D', '', ncm or '')
    fam = familia(desc)
    sug = fam[2] if fam else ''
    if tabela and sug and sug not in tabela:
        sug = ''
    if not n or not n.strip('0'):
        return {'ok': False, 'sug': sug, 'motivo': 'Produto cadastrado sem NCM', 'trocado': False, 'vazio': True}
    if len(n) != 8 or (tabela and n not in tabela):
        return {'ok': False, 'sug': sug if sug != n else '', 'motivo': 'NCM não existe na tabela oficial', 'trocado': False}
    if fam and not n.startswith(fam[1]):
        at = nome_ncm(n) or (tabela or {}).get(n, '')[:60]
        mot = f"{fam[0]}{'; NCM atual é de ' + at if at else ''}"
        return {'ok': False, 'sug': sug, 'motivo': mot, 'trocado': bool(sug) and macro(sug) != macro(n), 'de': at}
    return {'ok': True, 'sug': n, 'motivo': '', 'trocado': False}
