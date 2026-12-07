'use strict';
// Fisconforme · resumo fixo de cada malha (aparece abaixo de cada notificação na lista).
// Chave = código da malha no portal (o value do combo "Selecione uma malha"). Texto curto: o que a SEFIN cruzou e o que a equipe faz.
// Base legal só onde é certa e vigente; a explicação completa continua no "Entenda esta malha".
window.FC_RESUMOS = {
  // ---------- entrega e escrituração da EFD
  '10020': ['A EFD ICMS/IPI da competência não consta como entregue.', 'Transmitir a EFD da competência; se a empresa não estava obrigada, justificar.'],
  '10180': ['A EFD saiu sem o registro 1300 (movimentação diária de combustíveis), obrigatório para revendedor varejista de combustível.', 'Retificar a EFD incluindo o 1300 com as movimentações do LMC.'],
  '10940': ['A EFD saiu sem o registro 1300 (movimentação diária de combustíveis), obrigatório para revendedor varejista de combustível.', 'Retificar a EFD incluindo o 1300 com as movimentações do LMC.'],
  '10380': ['Há NF-e emitidas contra a empresa (entradas) que não estão escrituradas na EFD.', 'Conferir as notas; escriturar as que entraram e retificar a EFD. Se a operação não ocorreu, registrar o desconhecimento e justificar.'],
  '10061': ['Há NF-e de saída emitidas pela empresa que não estão escrituradas na EFD.', 'Escriturar as notas faltantes e retificar a EFD; se a nota foi cancelada, comprovar o cancelamento.'],
  '10100': ['NF-e de entrada de importação emitida pela empresa não está escriturada na EFD.', 'Escriturar a nota de importação (C100 com C120) e retificar a EFD.'],
  '10420': ['Há CT-e emitidos pela empresa que não estão escriturados na EFD.', 'Escriturar os CT-e (D100) e retificar a EFD; se foram cancelados, comprovar.'],
  '10580': ['Há BP-e (bilhetes de passagem) emitidos que não estão escriturados na EFD.', 'Escriturar os BP-e e retificar a EFD.'],
  '11080': ['Há NFCom (modelo 62) de entrada que não estão escrituradas na EFD.', 'Escriturar as NFCom de entrada e retificar a EFD.'],
  '10700': ['Nota de importação sem a Declaração de Importação no registro C120 da EFD, ou com dados divergentes.', 'Corrigir o C120 (número da DI/DUIMP, PIS e COFINS da importação) e retificar a EFD.'],
  '10720': ['Cadastro de itens da EFD (0200/0220) incoerente: código, NCM, unidade ou fator de conversão.', 'Corrigir o cadastro do item no 0200/0220 e retificar a EFD.'],
  '10660': ['Os arquivos do Convênio ICMS 115/2003 (notas modelo 21 e 22 de comunicação e energia) não foram entregues.', 'Gerar e entregar os arquivos da competência; se a empresa não emite esses modelos, justificar.'],
  '10540': ['Faltam as notas fiscais de cessão de meios de rede (telecomunicação) da competência.', 'Emitir/escriturar as notas da cessão de meios de rede ou justificar a ausência.'],

  // ---------- ICMS destacado × escriturado
  '10120': ['O ICMS destacado nas NF-e é diferente do ICMS escriturado na EFD.', 'Conferir nota a nota (base, alíquota, CST) e retificar a EFD; se a nota estiver errada, regularizar com carta de correção ou nota complementar, conforme o caso.'],
  '10440': ['O ICMS destacado nos CT-e é diferente do ICMS escriturado na EFD.', 'Conferir os CT-e e retificar a EFD.'],
  '10600': ['O ICMS destacado nos BP-e é diferente do ICMS escriturado na EFD.', 'Conferir os BP-e e retificar a EFD.'],
  '10320': ['O crédito de ICMS lançado na EFD é maior do que o ICMS destacado na NF-e de compra.', 'Conferir as notas: o crédito fica limitado ao imposto destacado no documento. Corrigir a EFD ou justificar (ex.: crédito por ajuste com base legal).'],
  '10780': ['O crédito de ICMS lançado na EFD é maior do que o ICMS destacado no CT-e.', 'Conferir os CT-e e ajustar o crédito ao valor destacado; retificar a EFD ou justificar.'],
  '11100': ['A tributação informada na nota (CST, alíquota, base) diverge da prevista para a mercadoria no RICMS/RO.', 'Conferir NCM, CEST e enquadramento (ST, isenção, redução); recolher a diferença ou justificar com a base legal.'],

  // ---------- créditos indevidos
  '10340': ['Crédito de ICMS escriturado na EFD acima do que o fornecedor do Simples Nacional informou na NF-e (CSOSN 101/201). Só vale o crédito destacado na nota — LC 123/2006, art. 23, § 1º.', 'Conferir as notas da competência e regularizar a diferença ou justificar.'],
  '10260': ['Crédito de ICMS aproveitado em compras de material de uso e consumo, que só passa a dar direito a crédito a partir de 2033 (LC 87/1996, art. 33, I).', 'Estornar o crédito indevido e retificar a EFD; se a mercadoria é insumo ou revenda, justificar.'],
  '10240': ['Crédito do ativo imobilizado aproveitado de uma só vez. O crédito é apropriado em 48 parcelas mensais (LC 87/1996, art. 20, § 5º).', 'Estornar o excesso, controlar pelo CIAP (Bloco G) e retificar a EFD.'],
  '10220': ['Crédito de ativo imobilizado lançado na apuração sem o Bloco G (CIAP) ou com valor diferente dele.', 'Ajustar o Bloco G e o crédito da apuração para os mesmos valores e retificar a EFD.'],
  '10300': ['Crédito de ICMS aproveitado de nota fiscal modelo 1/1A (papel), documento que hoje foi substituído pela NF-e na maioria das operações.', 'Conferir se o documento é válido para a operação; se não for, estornar o crédito.'],
  '10140': ['Crédito de ICMS aproveitado de NF-e cancelada ou denegada.', 'Estornar o crédito dessas notas e retificar a EFD.'],
  '10820': ['Crédito de ICMS de CT-e aproveitado por quem não é o tomador do serviço de transporte.', 'O crédito é só do tomador: estornar o crédito ou comprovar que a empresa é a tomadora.'],
  '10740': ['A transferência de crédito de ICMS para outra empresa não bate entre as escriturações (quem transfere × quem recebe) ou com a autorização.', 'Conferir a autorização e os ajustes nas duas EFDs e retificar a que estiver errada.'],
  '10500': ['O saldo credor a transportar no fim do mês não é o mesmo saldo credor anterior informado no mês seguinte.', 'Acertar o saldo credor entre as competências (registro E110) e retificar a EFD.'],
  '10980': ['A EFD tem ajustes de apuração (E111) que não combinam com o regime especial da empresa.', 'Conferir o regime especial e os códigos de ajuste usados; corrigir a EFD ou justificar.'],
  '10960': ['Venda com isenção para a Zona Franca de Manaus ou Área de Livre Comércio sem o estorno do crédito das entradas, quando a legislação exige.', 'Conferir se a operação tem manutenção de crédito garantida; se não tiver, estornar o crédito proporcional.'],
  '10900': ['Venda com benefício para a Área de Livre Comércio de Guajará-Mirim sem o registro de vistoria/internamento da mercadoria.', 'Comprovar o internamento (SUFRAMA) ou recolher o ICMS da operação.'],

  // ---------- ressarcimento de ST
  '10560': ['Ressarcimento de ICMS-ST lançado na EFD sem respaldo nos documentos ou com valores inconsistentes.', 'Conferir as notas e os cálculos do ressarcimento; corrigir a EFD ou justificar.'],
  '10360': ['Ressarcimento de ICMS-ST de períodos até 08/2021 com valores inconsistentes.', 'Conferir as notas e os cálculos do ressarcimento do período; corrigir a EFD ou justificar.'],

  // ---------- falta de destaque (mercadorias que saíram da ST)
  '11060': ['Saída de mercadoria que deixou a substituição tributária sem o destaque do ICMS na NF-e/NFC-e.', 'Revisar o cadastro fiscal dos produtos (tributação normal) e recolher o ICMS das saídas ou justificar.'],
  '10840': ['Saída de pneumáticos sem destaque de ICMS na NF-e/NFC-e: o item saiu da substituição tributária.', 'Corrigir a tributação dos produtos e recolher o ICMS das saídas ou justificar.'],
  '10860': ['Saída de ração tipo "pet" sem destaque de ICMS na NF-e/NFC-e: o item saiu da substituição tributária.', 'Corrigir a tributação dos produtos e recolher o ICMS das saídas ou justificar.'],
  '10880': ['Saída de eletrônicos, eletroeletrônicos ou eletrodomésticos sem destaque de ICMS: os itens saíram da substituição tributária.', 'Corrigir a tributação dos produtos e recolher o ICMS das saídas ou justificar.'],
  '10920': ['Saída de refrigerantes, águas ou outras bebidas sem destaque de ICMS: os itens saíram da substituição tributária.', 'Corrigir a tributação dos produtos e recolher o ICMS das saídas ou justificar.'],

  // ---------- pagamento
  '10460': ['ICMS declarado na EFD e não recolhido (ou recolhido a menor).', 'Conferir os DAREs da competência; recolher o saldo com acréscimos ou comprovar o pagamento.'],
  '10760': ['O DIFAL devido nas NF-e da competência não aparece na arrecadação (ou foi pago a menor).', 'Conferir as notas sujeitas ao DIFAL; recolher a diferença ou comprovar o pagamento.'],
  '11000': ['Mercadoria liberada pelo depositário (armazém) sem o recolhimento do ICMS devido.', 'Conferir as liberações; recolher o ICMS ou comprovar o pagamento.'],

  // ---------- Simples Nacional (PGDAS-D)
  '10160': ['A receita das NF-e emitidas é maior do que a receita declarada no PGDAS-D.', 'Conferir as notas e retificar o PGDAS-D; se houver nota cancelada ou devolução, justificar.'],
  '10080': ['A receita das NF-e emitidas é maior do que a declarada no PGDAS-D (períodos até 04/2019).', 'Conferir as notas e retificar o PGDAS-D do período ou justificar.'],
  '10680': ['A receita dos CT-e emitidos é maior do que a declarada no PGDAS-D.', 'Conferir os CT-e e retificar o PGDAS-D ou justificar.'],
  '10640': ['A receita das notas modelo 21/22 (comunicação/energia) é maior do que a declarada no PGDAS-D.', 'Conferir as notas e retificar o PGDAS-D ou justificar.'],
  '11020': ['A segregação das receitas no PGDAS-D (ST, monofásico, isenção etc.) não bate com as NF-e/NFC-e.', 'Conferir a tributação dos itens vendidos e retificar a segregação no PGDAS-D.'],
  '11040': ['Os recebimentos informados pelas operadoras de cartão e PIX (meios de pagamento) são maiores do que a receita declarada no PGDAS-D.', 'Conferir as vendas do período e retificar o PGDAS-D ou justificar (ex.: recebimentos que não são receita).'],
  '10800': ['Os recebimentos informados pelas operadoras de cartão e PIX (meios de pagamento) são maiores do que as vendas com NF-e/NFC-e.', 'Conferir se todas as vendas tiveram nota; justificar o que não é venda ou regularizar.'],

  // ---------- outras
  '10280': ['A empresa não registrou a manifestação do destinatário em NF-e emitidas contra ela.', 'Registrar a manifestação (confirmação, desconhecimento ou operação não realizada) e justificar.'],
};

// O portal às vezes não traz o código: procura também pelo nome da malha.
window.FC_RESUMO = (cod, desc) => {
  const R = window.FC_RESUMOS;
  if (cod && R[cod]) return R[cod];
  const n = (s) => String(s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/\s+/g, ' ').trim();
  const NOMES = window.FC_RESUMO_NOMES || (window.FC_RESUMO_NOMES = {
    'omissao de entrega de declaracao - efd': '10020', 'omissao do registro 1300 no sped': '10180', 'diferenca no valor do icms - nf-e x efd': '10120',
    'inconsistencia na transferencia credito para outra empresa': '10740', 'cobranca de icms inadimplido': '10460', 'diferenca de receita bruta - nf-e x pgdas': '10160',
    'ajustes incompativeis com regime especial': '10980', 'falta de registro de nfe de saida na efd': '10061', 'diferenca no valor do icms - ct-e x efd': '10440',
    'diferenca de receita bruta - ct-e x pgdas': '10680', 'diferenca no valor do icms - bp-e x efd': '10600', 'diferenca de receita - nf (modelo 21 ou 22) x pgdas': '10640',
    'inconsistencia no registro 0200 e/ou 0220 da efd icms/ipi': '10720', 'falta de registro de bp-e emitidos na efd': '10580', 'credito integral de ativo imobilizado': '10240',
    'credito uso ou consumo': '10260', 'credito fiscal oriundo de nota fiscal modelo 1': '10300', 'ressarcimento icms st ate 08-2021': '10360',
    'ausencia de manifestacao do destinatario na nf-e': '10280', 'credito efd diferente do destacado na nfe': '10320',
    'ausencia ou inconsistencia na escrituracao da declaracao de importacao (di) na efd (registro c120)': '10700',
    'aproveitamento de credito - nfe canceladas ou denegadas': '10140', 'omisso de entrega de arquivo previsto no convenio 115/03': '10660',
    'omissao de notas fiscais de cessao de meios de rede': '10540', 'ausencia de registro de entrada de nfe na efd': '10380', 'falta de registro de ct-e emitidos na efd': '10420',
    'credito de nfe do simples nacional': '10340', 'falta de destaque de icms em nfe/nfce (pneumaticos)': '10840', 'falta de destaque de icms em nfe/nfce (racao tipo "pet")': '10860',
    'falta de destaque de icms em nfe/nfce (eletronicos, eletroeletronicos e eletrodomesticos)': '10880', 'falta de destaque de icms em nfe/nfce (refrigerantes, aguas e outras bebidas)': '10920',
    'liberacao de mercadoria sem recolhimento de icms (depositario)': '11000', 'diferenca segregacao de receita notas fiscais (nf-e/nfce) x pgdas-d': '11020',
    'diferenca mpg x pgdas-d': '11040', 'ressarcimento icms st': '10560', 'estorno de credito venda para zfm ou alc': '10960',
    'diferenca no transporte de credito acumulado para o periodo seguinte': '10500', 'falta de registro de nfe de entrada - importacao - na efd': '10100',
    'diferenca de receita bruta - nf-e x pgdas - ate 201904': '10080', 'credito ativo imobilizado sem ou com diferenca de vlr no bl g': '10220',
    'diferenca nfe x arrecadacao difal': '10760', 'diferenca mpg x nfe/nfce (venda)': '10800', 'credito cte por contribuinte nao tomador do servico': '10820',
    'falta de registro de vistoria ou passagem - nfe para alcgm': '10900', 'ausencia de registro de entrada de nfcom na efd icms ipi': '11080',
    'divergencia de tributacao de mercadoria': '11100', 'credito efd diferente do destacado no cte': '10780', 'ausencia de registro 1300 na efd icms ipi': '10940',
    'falta de destaque de icms em nfe/nfce - itens que sairam do st': '11060',
  });
  const c = NOMES[n(desc)];
  return c ? R[c] : null;
};
