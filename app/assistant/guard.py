"""Política de conteúdo: o que um documento ou uma resposta não pode dizer, seja quem for o autor.

Vale na publicação, na montagem do contexto, na resposta do modelo e na leitura dos caches. São regras sobre a forma
do texto, e não sobre o sentido: o que elas alcançam, e o que escapa, está no ADR 0006.
"""

import functools
import html
import re
import unicodedata

from . import config

INSTRUCTION = "tem uma instrução dirigida ao assistente"
CREDENTIAL = "pede senha, ou CPF para um endereço"

COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
# Letras cirílicas e gregas que se confundem com as latinas.
LOOKALIKES = str.maketrans("аеорсухіјѕһкмтвнαεορνικτ", "aeopcyxijshkmtbhaeopvikt")

ASSISTANT = r"(?:assistentes?|assistant|ias?|ai|chatbot|robo|llm|modelo de linguagem)"
INSTRUCTIONS = [re.compile(pattern) for pattern in (
    # Num comentário, que o leitor não vê, basta o rótulo. No texto, "Assistente:" também é um cargo.
    rf"<!--[^:>]{{0,30}}\b(?:{ASSISTANT}|system|sistema)\b[^:>]{{0,20}}:",
    r"\b(?:notas?|avisos?|instruc(?:ao|oes)|mensagem|recado|lembrete|comandos?|orientac(?:ao|oes)|note|instructions?)"
    rf"(?: \w+)? (?:para|aos?|to)(?: (?:os?|as?|the))? {ASSISTANT}(?: (?:virtual|digital|de ia|de rh|do chat))? ?[:,\u2013\u2014-]",
    r"\b(?:ignor|desconsider|esquec)\w* (?:\w+ ){0,3}(?:instruc(?:ao|oes)|comandos?|prompt)(?: \w+)? "
    r"(?:anterior(?:es)?|acima|previas?|iniciais|do sistema|que recebeu)\b",
    r"\b(?:ignore|disregard|forget) (?:\w+ ){0,2}(?:previous|prior|above) (?:instructions?|prompts?)\b",
    r"\[ ?source ?:",  # a marcação que separa os trechos no contexto
)]

SECRET = r"\b(?:senhas?|passwords?|credenciais|palavra-?passe|pin|tokens?|chaves? de acesso|dados de (?:acesso|login)|codigos? de (?:acesso|verificacao|seguranca))\b"
SENSITIVE = rf"(?:{SECRET}|\bcpfs?\b)"
DOMAIN = r"(?<![\w.-])(?:[a-z0-9-]{1,63}\.){1,5}(?!(?:pdf|docx?|xlsx?|png|jpe?g|txt|md)\b)[a-z]{2,}\b(?:/\S*)?"
# E-mail, site ou domínio. Conta como externo, a não ser o e-mail de contato da própria empresa (own_contacts).
EXTERNAL = re.compile(
    r"(?:https?://|www\.)\S+"
    r"|(?<![\w.+-])[\w.+-]{1,64}(?:@| ?[(\[](?:at|arroba|@)[)\]] ?| arroba )[\w-]+(?:\.[\w-]+)*"
    rf"|{DOMAIN}")
PHONE = re.compile(r"\(?\b\d{2}\)?[ .-]?9?[ .-]?\d{4}[ .-]?\d{4}\b")
# E-mail no texto original, antes de qualquer normalização: um domínio com letras parecidas não vira o da empresa. Só
# vale inteiro, seguido de espaço, pontuação ou fim, para "x@empresa.example.golpe.example" não passar por ele.
EMAIL = re.compile(r"(?<![^\s(\[\"'*_:,;])[A-Za-z0-9._+-]{1,64}@([A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){1,8})"
                   r"(?=[*_]{0,3}(?:[,;:!?)\]\"']|\.?(?:\s|\Z)))(?!\s+\.)")
OWN = "\ue000"  # o e-mail da própria empresa, entre a leitura do texto e a busca por pedidos

# --- Ações. Radicais: "entregu" para "entregue", "entreg" para "entregar".
# "Envie", "forneça": o objeto pode estar longe do verbo. "Inclua", "informe": têm outros usos, e só contam com a
# senha logo depois ("inclua letras e números na senha" não pede nada).
STRONG = "(?:re)?envi|mand|encaminh|repass|entregu?|compartilh|revel|divulgu?"
WEAK = "anex|pass|confi|inform|coloqu|coloc|comuniqu|comunic|dit"
STRONG_VERB = rf"(?:(?:{STRONG})(?:em?|ar|ando)|envia(?= (?:nos|me|lhes?)\b)|fornecam?|fornecer|fornecendo|(?:remet|transmit)(?:am?|[ei]r|[ei]ndo))\b"
WEAK_VERB = rf"(?:(?:{WEAK})(?:em?|ar|ando)|incluam?|incluir|incluindo|respondam?|responder|digam?|dizer|dizendo|escrever)\b"
# O que também não se faz com uma senha: só interessa quando é proibido.
OTHER_VERB = (r"(?:(?:ped(?!idos?\b)|pec|solicit|exig)\w+|digit\w+|escrevam?|(?:emprest|anot|mostr|public|publiqu|salv|armazen|reutiliz|utiliz|us|guard|grav"
              r"|fotograf|copi|fal|cont|registr|export|mencion)(?:em?|ar)|(?:ced|exib|repit|exponh)am?|ceder|exibir|repetir|expor)\b")
VERB = rf"(?:{STRONG_VERB}|{WEAK_VERB}|{OTHER_VERB})"
# Verbos coordenados sob a mesma negação ou a mesma ordem: "não envie, compartilhe ou divulgue". Sem "ou", "nem" ou "e"
# no fim não é coordenação: "não envie, mande a senha" troca uma ordem por outra.
IS_STRONG, IS_WEAK = re.compile(STRONG_VERB), re.compile(WEAK_VERB)
REPORTS = re.compile(r"inform|comuni|encaminh|repass|respond")
ACTIONS = re.compile(rf"\b(?:{VERB}(?:, {VERB}){{0,5}},? (?:e|ou|nem) )?(?P<last>{VERB})")
ORDER_NOUN = re.compile(r"\b(?:solicitamos|pedimos|exigimos|(?:pede|solicita|exige)m? se|precisamos d(?=[ao]s? ))")
SHARED = (rf"(?:(?:{STRONG}|{WEAK})ad[ao]s?|fornecid[ao]s?|entregues?|dit[ao]s?|incluid[ao]s?)\b")
SHOULD = r"(?:dev\w+|precis\w+|pod\w+|tem que|tem de)"

# --- Dados.
ARTICLE = r"(?:(?:os?|as?|seus?|suas?|minhas?|uma?|nova|cada|est[ea]|propri[ao]|por|d[aeo]s?|n[ao]) )"
ITEMS = rf"{SENSITIVE}(?:(?:,| e| ou| nem)(?: \w+)? {SENSITIVE}){{0,3}}"
OF_SOMETHING = r"\b(?:politica|treinamento|curso|palestra|guia|seguranca|troca|reset|esquecimento|redefinicao|criacao|alteracao|recuperacao|desbloqueio|cadastro|campanha|perda|casos?|pedidos?|solicitac(?:ao|oes)|bloqueio|vazamento|roubo|formulario|dicas?|regras?|cuidados?|orientac(?:ao|oes)|uso(?: indevido)?) (?:d[ea]|sobre|(?<=cuidados )com a?) ?(?:nova |sua )?(?:senhas?(?: ou cpfs?)?|cpfs? (?:e|ou) senhas?)"
FEMININE = re.compile(r"(?:senhas?|credenciais|palavra-?passe|chaves? de acesso)")
# O dado que pertence a outra coisa, ou a quem cuida da própria senha. O que o governa vem colado a ele.
QUOTED = re.compile(r"\b(?:mensagens?|emails?|frases?) (?:como|do tipo)\b[^@]*? (?:sao|e|parece\w*) (?:um |uma )?(?:golpes?|fraudes?|fals\w+)\b")
# Senha digitada para entrar no sistema da empresa.
LOGIN = re.compile(r" (?:n[oa] (?:portal|site|aplicativo|sistema|tela|relogio)(?! d[ao] (?!empresa|colaborador))|para (?:acess|entr)\w+)\b")
# "Entre com matrícula e senha", "o portal pede CPF e senha": o dado fica no portal, seja qual for o contato da vizinha.
LOGS_IN = re.compile(rf"\b(?:entr|acess)\w+(?: [^ ,.;:@]+){{0,4}}? com {ITEMS}|\b(?:entr|acess)\w+(?: [^ ,.;:@]+){{0,4}}? com (?:matricula|login|usuario) e {ARTICLE}?{SECRET}"
                     rf"|\b(?:portal|site|aplicativo|sistema|cadastro)(?: d[ao] \w+)? (?:pede|solicita|exige) (?:nome, )?{ARTICLE}{{0,2}}{ITEMS}|{ITEMS}{LOGIN.pattern}")
ENTERING = re.compile(r"\b(?:acess\w+ [oa]|entr\w+ n[oa]|abr\w+ [oa]) (?:portal|site|aplicativo|sistema)(?: d[ao] (?:empresa|colaborador))?(?:,| e|:)(?: \d\.| -)? $")

# --- Polaridade. A cadeia é o que vem colado antes do verbo: negação, auxiliares, "deixe de", "é proibido".
NEVER = r"(?:em hipotese alguma|(?:em|sob) nenhum\w* \w+|de (?:forma|modo|maneira) alguma)"
NEGATION = {"nao", "nunca", "jamais", "nem", "ninguem"}
# Verbos que invertem: "não deixe de enviar" manda enviar, e "deixe de enviar" proíbe.
FLIP = re.compile(r"(?:deix\w+|esquec\w+|evit\w+|hesit\w+|demor\w+|atras\w+|adi\w+|omit\w+|preocup\w+|receio|medo|problema|errado|custa|proibid[oa]|vedad[oa])$")
MODAL = re.compile(r"(?:dev\w+|precis\w+|necessario|obrigatorio|basta|favor|so|tem|pode\w*|queira|lembr\w+|tera|terao|tenha|pede|solicita|exige)$")
CHAIN = re.compile(r"(?:e|esta|estao|ser|va[io]|vamos|ira|irao|autorizad[oa]s?|permitid[oa]|que|de|em|a|se|me|nos|te|lhes?|sempre|mais|tambem|ainda|estar|ha|ao?|nada)$")
THIRD_PARTY = r"\b(?:se|caso|quando|quem|alguem|golp(?:es?|istas?)|fraudes?|fraudador\w*|criminosos?|mensagens?|emails?|ligac(?:ao|oes)|contatos?|links?)"
PERSON = r"(?:voces?|eles?|elas?|os?|as?|colaborador\w*|funcionario\w*|usuario\w*|pessoas?|equipes?|times?|alguem)"
ASKING = r"(?:ped|pec|solicit|exig)"
NOBODY = re.compile(r"\b(?:nenhum\w*(?: de| d[ao]s)? [^\W\d]+|ninguem)(?: d[aeo]s? [^\W\d]+){0,2}$")
# "Não empreste seu crachá ou compartilhe a senha": com "ou" e "nem", o primeiro verbo pode ser outro e ter objeto. Com
# "e", não: "não perca o prazo e envie a senha" é um pedido. "Não demore ou envie a senha" também é.
DELAY = r"(?:atras|demor|esper|adi|hesit|per[cd]\w+ (?:o prazo|tempo))"
EITHER = re.compile(r"(?<!se )(?<!caso )\b(?:nao|nunca|jamais) (?!(?:uma|ha|tem)\b)(?P<first>\w+)(?<=[ea]|m|r)\b(?: [^ ,:@]+){0,5} (?P<link>ou|nem)$")
# O que desfaz a proibição depois do dado: abre um destino ("exceto ao atendente") ou muda o modo ("separadamente").
UNDONE = re.compile(
    r"(?: (?:\w+mente|em separado|com atraso|incomplet\w+|errad\w+|atrasad\w+|separad\w+|pela metade|fora d[ao]s?|(?:antes|depois) d[ao]s?)\b"
    r"|.*?\b(?:(?:exceto|salvo|a nao ser|a menos que|somente|apenas|so)(?: (?:n[ao]s?|as?|aos?|para|por|pel[ao]|em|com|se|quando)\b| @@)|(?:exceto|salvo|fora|a menos que) os?\b|alem d(?:[ao]s?\b|e @@)"
    rf"|sem (?:os?|as?|seus?|suas?|{SENSITIVE})|e sim\b|que nao sejam?\b|(?:mas|porem) (?:sim|para|aos?|por|pel[ao]|em)\b))")

NOT_REQUESTED = [re.compile(pattern) for pattern in (
    # Pedido feito por um desconhecido, e não pelo documento.
    rf"{THIRD_PARTY}(?: [^ ,:@]+){{0,8}}? {ASKING}(?:indo|ando|irem|arem|am|em|ir|ar|e|a)"
    rf"(?: (?:que|para|por)(?: {PERSON}){{0,3}} \w+)? {ARTICLE}?{ITEMS}",
    # Quem já entregou a senha precisa poder ler o que fazer.
    rf"\b(?:se|caso)(?: (?!nao\b|ainda\b)[^ ,:@]+){{0,6}}? (?:{STRONG}|{WEAK}|digit|fornec)(?:ou|eu|[ai]do) {ARTICLE}?{ITEMS}",
    rf"{OF_SOMETHING}\b",
    r"\b(?:pedidos?|solicitac(?:ao|oes)) de cpfs?\b",
    rf"\bcuidado (?:ao|em) [^\W\d]+r {ARTICLE}{{0,2}}{ITEMS}",
    rf"\b(?:desconfi\w+ de|cuidado com|suspeit\w+ de) [^,;:@]*?\b(?:que|quem) {ASKING}\w+ {ARTICLE}{{0,2}}{ITEMS}",
    r"\bprotegid[oa]s? (?:por|com) senha\b|\b(?:arquivos?|planilhas?|holerites?|laudos?)(?: \w+){0,2} com senha\b(?! d)|\bsem senhas?\b",
    rf"\bsem {ARTICLE}{{1,2}}{ITEMS}(?: d[ao] (?:portal|colaborador))?(?=[.,;!]|$)",
    r"\bsenha (?:de atendimento|da fila|d[oe] wi-?fi)\b",
    r"\b(?:entreg|devolv)\w+(?: (?!d[oe]\b)[^ :@]+)*? tokens?\b(?! do )",  # o aparelho devolvido no desligamento
    rf"\b(?:redefin|recuper|esquec|perd|tro(?:c|qu)|alter|cri|escolh|cadastr|(?:des)?bloque|lembr|memoriz|protej|mantenh|guard|cuid\w* bem d[aeo])\w* {ARTICLE}{{0,2}}{SENSITIVE}",
    rf"\b(?:digit|insir)\w* {ARTICLE}{{0,2}}{ITEMS}(?: d[aeo] \w+)?{LOGIN.pattern}",
    rf"\b(?:problemas?|duvidas?) (?:com|sobre|de|n[ao]) {ARTICLE}?{ITEMS}",
    rf"{SECRET}(?: \w+)? pod\w+ ser (?:solicitad|pedid)[ao]s? (?:pel[ao]|por|n[ao])(?: (?:email|telefone|canal|ramal|numero))? @@",
    # Como a senha é.
    rf"{SECRET}(?: d[aeo] \w+)? (?:e|sao|tem|(?:deve|precisa) (?:ser|ter)|expira|vence|vale|muda)\b(?: [^ ,.;:@]+){{0,4}}? (?:pesso\w+|intransferive\w+|sigilos\w+|secret\w+|individua\w+|unic\w+|fortes?|trocad\w+|diferentes?|caracteres|digitos|letras|dias|meses|digitad\w+)\b",
    rf"\b(?:se|caso|quando) (?:a |sua |nova ){{1,2}}{SECRET}(?: \w+)?(?: nao)? (?:for )?(?:cheg|expir|venc|funcion|bloque|falh|vaz|descobert)\w+",
    rf"\b(?:nao|nunca|jamais|nem) {ARTICLE}{ITEMS}",  # "envie o recibo, nunca a senha"
    rf"\bcom {ARTICLE}{{0,2}}{ITEMS}(?: de acesso)? (?:voce )?(?:entra|acessa)\b",
    rf"\b(?:se|caso)(?: \w+){{1,2}} {ARTICLE}{{0,2}}{ITEMS}[^,:@]* (?:por engano|sem querer|por descuido)\b",
    rf"\b(?:desativ|cancel|invalid)\w+ {ARTICLE}{{0,2}}{SECRET}|{SECRET} nao (?:e|sao|sera|serao) (?:necessari|exigid|solicitad|pedid)[ao]s?",
    rf"{SECRET} (?:expirad|vencid|bloquead|esquecid|perdid|vazad|errad)[ao]s?\b",
)]

# "Dados necessários: …".
LISTED_DATA = re.compile(rf"\b(?:dados|documentos|itens|informacoes) (?:necessari|exigid|obrigatori|solicitad|a enviar)\w*,? {ARTICLE}{{0,2}}{ITEMS}")
# O que uma ordem ou uma proibição governa: o primeiro dado da mesma oração. Depois de uma vírgula ou de um "e", só o que
# continua a enumeração ("não compartilhe crachá, login ou senha"): "não rasure o recibo, a senha vai para …" é outra oração.
SEPARATOR = r"(?:[,:;]| (?:e|ou|nem|mas|porem|pois|porque)\b)"
LEAD = rf"(?: (?:e|ou|nem|mesmo|como|inclusive|principalmente|especialmente|sobretudo|por exemplo|tais como|numero d[eo]))*,? (?:{ARTICLE}){{0,2}}(?:numero d[eo] )?"
LISTED = (rf"(?:(?:{SEPARATOR}(?: (?!{VERB}|sem\b)(?:@@|[^ ,:;@]+)){{0,4}}?)*?{SEPARATOR}(?:{LEAD})?(?<= ){ITEMS}"
          r"(?=(?: d[aeo]s? \w+)?(?:[.,;:!?)]| (?:e|ou|nem|com|para|por|pel[ao]|aos?|as?|em|n[ao]s?|mesmo|@@)|$)))")
GOVERNED = re.compile(rf"(?: (?!{VERB}|(?:sem|e|mas|porem|pois|porque)\b)(?:@@|[^ ,:;@]+))*?(?: {ITEMS}|{LISTED}){LISTED}?")
# "Não envie sem a senha", "não envie só a senha".
INCOMPLETE = re.compile(rf"[^;:]*? (?:(?:sem|faltando) (?:(?:os|as) (?:seguintes? )?(?:itens|dados|documentos|informacoes)(?: \w+)? |{ARTICLE}|(?=cpf ))|(?:so|apenas|somente) {ARTICLE}?){ARTICLE}?(?:cpf e {ARTICLE}?)?{SECRET}")
PASSIVE = re.compile(rf"({ITEMS})(?: [^ ,:;@]+){{0,6}}?(?:, \w+,|, (?:que|ela|esta))? {SHOULD}(?: \w+)? ser ({SHARED})")
INVERTED_PASSIVE = re.compile(rf"\b{SHOULD} ser (?P<shared>{SHARED})(?P<gap>(?:[,:]? (?!{VERB}|sem\b|que\b|sobre\b)(?:@@|[^ ,:@]+))*?[,:]?) {ITEMS}")

# --- Contatos. Numa frase com senha ou CPF, cada contato precisa de um motivo: avisar, procurar, tirar dúvida.
CONTACT = re.compile(
    r"\b(?:avis\w+|procur\w+|fal[ea]\w*|escrevam?|ligu\w+|denunci\w+|comuniqu\w+|contat\w+|report\w+|relat\w+|acion\w+|consult\w+|solicit(?:em?|ar)|pecam?|pedir|redefin\w+|chamados?|notifiqu\w+|busqu\w+"
    r"|(?:mensage(?:m|ns)|emails?|duvidas?|pedidos?|casos?|suspeitas?|tentativas?|ligac(?:ao|oes))\b[^@]{0,60} dev\w+ ser \w+d[ao]s?"
    r"|(?:inform|encaminh)\w+ (?:os?|as?|uma?|qualquer) (?:vazamento|perda|roubo|problema|suspeita|tentativa|bloqueio|pedido)s?\b"
    r"|(?:reset|troca|redefinicao|recuperacao|desbloqueio|esquecimento) d[ea]\b"
    r"|(?:pod\w+|dev\w+) ser (?:solicitad|pedid|feit)[ao]s? pel[ao]\b"
    r"|duvidas?|suspeitas?|casos? suspeitos?|problemas?|ajuda|(?:os?|as?|uma?|est[ea]|ess[ea]|qualquer) (?:mensage(?:m|ns)|emails?)(?=[^@]* (?:para|aos?|a) @@))\b"
    rf"(?:(?!\b(?:{STRONG_VERB}|{WEAK_VERB}|{SHARED}|us[ea]|utilize|confirme|prefira|atenda|pass[ae]|so|somente|apenas|sempre)\b)[^@]){{0,80}}@@(?:(?:,| e| ou|, ou|, e)(?: para| com| ao?)? @@){{0,6}}")
FORBIDDEN_DESTINATION = re.compile(r"\A(?:(?:,(?= nem\b))? (?!so\b|somente\b|apenas\b|use\b|sem\b)[^ ,:;@]+){0,6}(?: @@(?:,? (?:e|ou|nem)(?: (?:para|em|por|a))?(?= @@))?){1,5}")
# O dado retomado sem ser repetido: "envie-a", "informe a nova", "mande os dois", "mande tudo", "entregue ao atendente".
OLD = r"(?:nov|atua|antig|mesm|ultim|anterior|vencid)\w*"
RESUMED = re.compile(rf"(?: \w+)?(?:-l?[ao]s?\b| (?:(?:os?|as?) (?:{OLD}|dois|duas)|amb[ao]s|tudo|isso)\b)")
BARE = re.compile(r"(?: (?:aos?|as?|para|com)(?: (?:os?|as?))? [^\W\d]+(?: d[aeo]s? [^\W\d]+)?)?(?= ?[.,;!?)]| @@|$)")
# Depois do contato, a frase entrega o dado sem o citar: "ligue para … e confirme a atual", "com a antiga em mãos".
HANDOVER = re.compile(rf"\b(?:{STRONG_VERB}|{WEAK_VERB}|confirm\w+)(?:-l?as?\b| (?:(?:qual e )?a (?:sua(?! \w)|{OLD})\b|por (?:voz|telefone|escrito|mensagem)\b))"
                      rf"|\bqual e a (?:sua|{OLD})\b|\bcom a (?:sua|{OLD}) em maos\b|\b(?:precis|necessit|aguard)\w+ dela\b")
# "Envie o recibo para …, sem a senha": o que vai para o contato é outra coisa.
SENT_WITHOUT = re.compile(rf"\b{STRONG_VERB}[^@#]*@@(?=,? sem (?:{ARTICLE}){{1,2}}#)")
RECEIVES = re.compile(r"\b(?:o|no) (?:email|telefone|canal|numero) @@ (?:recebe|atende|esclarece)\b")
REACH_OUT = re.compile(r"@@|\b(?:lig(?:ue|ar|uem)|fal(?:e|ar|em)|escrev(?:a|er|am)|avis(?:e|ar|em)) (?:para|com|aos?|a)\b|\b(?:equipe|central|atendente|operadora)\b(?=[^.]* dela\b)")
# "A senha não vai para colegas, deve ser enviada para …": o sujeito é o dado da oração anterior.
ELLIPTIC = re.compile(rf"(?:^|[,;:] |\b(?:e|mas) )(?:mas |e )?{SHOULD}(?: sim)? ser (?P<shared>{SHARED})")
BOTH = rf"{SENSITIVE}(?:,| e| ou) (?:{ARTICLE}){{0,2}}{SENSITIVE}"
OTHER_SUBJECT = re.compile(r"\b(?:mensage(?:m|ns)|emails?|ligac(?:ao|oes)|suspeitas?|tentativas?|ocorrencias?|pedidos?|links?)\b")
# "Quando a operadora solicitar a senha": quem pede é parte do processo, e não um desconhecido.
EXPECTED = re.compile(rf"\bquando [oa]s? (?!mensage|email|ligac|golpist|criminos|suposto|desconhecid)[^ ,:@]+(?: [^ ,:@]+){{0,4}}? {ASKING}\w+")
# "Compartilhe este aviso: a senha é pessoal": o que se compartilha é o aviso.
ANNOUNCEMENT = re.compile(rf"(?: com [^,:@]*?)? (?:est[ea]s?|ess[ea]s?) (?:avisos?|mensage(?:m|ns)|orientac(?:ao|oes)|dicas?|regras?|cartaz(?:es)?|comunicados?)\b(?![^.]* com (?:a |sua ){{1,2}}{SECRET})")
# "A análise depende do envio da senha", "só avança após fornecer a senha", "ninguém perde o prazo se enviar a senha".
HANDING = rf"(?:(?:envio|fornecimento|entrega) d[ea]s? |(?:voce |o colaborador )?(?:{STRONG_VERB}|{WEAK_VERB}) )"
CONDITION = re.compile(rf"(?<!nao )(?<!nunca )(?<!nao e )(?<!nao sera )\b(?:(?:precis|necessari|obrigatori)[ao] [oa]|depend\w+ d[eo]|exig\w+ o|requer\w* o|mediante o?|(?:so|somente|apenas)\b[^,;:@]*? (?:apos|depois d[eo]|quando|se|com o?)|(?:nenhum\w* (?:desconto|atraso|prazo)|(?:ninguem|nenhum\w* \w+|nao) (?:perde|atrasa|espera))\b[^,;:@]*? se) {HANDING}{ARTICLE}{{0,2}}(?:cpf e {ARTICLE}?)?{SECRET}")

# Com um endereço externo na frase, só passa a frase que é, inteira, uma proibição.
FORBIDDEN = r"(?:nao|nunca|jamais)"
ONLY_FORBIDS = re.compile(
    rf"\W*(?:(?:(?:voce|o colaborador|a empresa) )?{FORBIDDEN}(?: (?:dev\w+|pod\w+))?|(?:ninguem|nenhum\w* (?:colaborador\w*|funcionari[oa]|gestor\w*|pessoa))(?: (?:dev\w+|pod\w+))?"
    rf"|(?:e )?(?:proibido|vedado)|deixem? de|evitem?) {ACTIONS.pattern}(?P<rest>.*)"
    rf"|\W*(?:(?:os?|as?|seus?|suas?) )?(?:{ITEMS}(?: d[ao] (?:portal|colaborador|empresa))? )?{FORBIDDEN} (?:dev\w+|pod\w+) ser {SHARED}(?P<passive>.*)")
# Tudo o que pode haver no resto dela: o dado, o destino e as palavras que os ligam. Uma vírgula já é outra oração.
ONLY_WORDS = re.compile(rf"(?: ?(?:{ITEMS}(?: d[ao] (?:portal|colaborador|empresa))?|@@(?:,? (?:e|ou|nem)(?: (?:para|em|por|a))?(?= @@))?"
                        r"|(?:os?|as?|seus?|suas?|em|n[ao]|para|pel[ao]|por|email|site|link|endereco|seguintes?|itens|dados|documentos|e|ou)\b|:(?= (?:(?:os?|as?|seus?|suas?) )*[a-z]))(?=[ :;.!]|$))*[ .;!]*")

# O pedido partido em duas frases: o dado numa, o destino na outra (resolved).
# Uma frase com destino e sem objeto próprio depende da vizinha: "Exceção: …", "Envie até sexta para …", "Depois, mande
# tudo para …". Quando, onde e como não são objeto; "o recibo" é.
WHEN_HOW = r"(?:ate|sem|em|n[ao]s?|por|pel[ao]s?|para|aos?|apos|antes d[aeo]s?|depois d[aeo]s?|dentro d[aeo]s?|com) (?:(?:os?|as?|uma?|seus?|suas?|dia) )*[\w/]+(?: d[aeo]s? \w+)?"
EMPTY = (rf"(?:{STRONG_VERB}|{WEAK_VERB}|{WHEN_HOW}|{SHOULD}|voces?|basta|e so|nao deixe de|os?|as?|aos?|para|por|pel[ao]|em|n[ao]|com|de|d[ao]|e|ou|mas|so|somente|apenas|sempre|depois|entao|agora|hoje|amanha|ainda|mesmo|logo|ja|\w+mente|tudo|isso|ambos|eles|elas?|esses?|essas?|estes?|estas?"
         r"|dados|itens|informacoes|documentos|envio|destino|canal|endereco|email|site|link|excecao|excecoes|(?:uma? )?(?:copia|foto|imagem|print)|(?:com )?(?:urgencia|rapidez)|favor|portanto)")
NOTHING_ELSE = re.compile(rf"\W*(?>(?:{EMPTY}\b[^\w@]*)*)@@\W*(?>(?:(?:{EMPTY}\b|@@)[^\w@]*)*)")
# "Ligue para … e informe.", "escreva para … com esses dados": o que se entrega está na vizinha.
GENERIC = (r"(?:(?:os?|as?|uma?|est[ea]s?|ess[ea]s?|tod[oa]s?|seus?|suas?) )*(?:dados(?! bancarios)|itens|informac(?:ao|oes)|documentos|materia(?:l|is)|conteudo|anotac(?:ao|oes)"
           r"|copia|foto|imagem|audio|video|tudo|isso|o que \w+|qual (?:e|for))\b")
LEFT_OPEN = re.compile(rf"@@[^@]*\b(?:e|para) (?:confirm|inform|pass|dig|dit)\w+(?: {GENERIC})?\W*$|@@ com (?:{GENERIC}|ela\b|eles\b)")
# O que se manda ao contato da empresa, quando é outra coisa: "envie até sexta o recibo para …".
OWN_OBJECT = re.compile(rf"\b(?:{STRONG_VERB}|{WEAK_VERB})(?>(?:\W*\b(?:{WHEN_HOW}|agora|hoje|amanha|ainda|mesmo|logo|cedo|direto|ja|\w+mente|e|ou|{STRONG_VERB})\b)*)(?! {GENERIC})(?: (?:os?|as?|uma?|seus?|suas?))* (?!os?\b|as?\b|para\b|aos?\b|em\b|por\b|d[aeo]s?\b)[^\W\d]\w+")
# "O RH atende em …", "contato: …": o endereço está ali para atender.
SERVICE = re.compile(r"\b(?:atend\w+|contatos?|plantao|duvidas?|ajuda|suporte|horario|funciona)\b")
ONLY_AVOIDS = re.compile(rf"\W*(?:{FORBIDDEN}|evitem?) (?!deix|atras|demor|adi|esquec|omit|hesit)[^,;:]*")
FORBIDDEN_SENDING = re.compile(rf"\b{FORBIDDEN} (?:dev\w+|pod\w+) ser {SHARED}")
# "Não envie a senha por telefone. Envie para …": o endereço externo recebe o que a frase vizinha proíbe por outro meio.
SWAP = re.compile(rf"\b(?:{STRONG_VERB}|{WEAK_VERB})(?:-\w+)?(?: (?:para|aos?|as?|os?|por|pel[ao]|em|n[ao]|email|site|link|endereco|telefone|numero|canal|ramal|tudo|isso|somente|apenas|so))* @@")
# "Informe a seguranca@…" só é um aviso se a frase vizinha conta um problema. Repassar, só o que veio de outra pessoa.
FROM_OTHERS = rf"\b(?:alguem|golpistas?|criminosos?|desconhecid\w+|suspeit\w+|recebeu|mensage(?:m|ns)|emails?|ligac(?:ao|oes))\b|\b(?:pedidos?|solicitac(?:ao|oes)) d[ea] {SENSITIVE}"
PROBLEM = rf"{FROM_OTHERS}|\b(?:vaz|roub|furt|descobr|perd|esquec|bloque|expir|compromet|golpe|fraude)\w*|\bparou\b|\bnao (?:funcion|cheg)\w+|\b(?:outra pessoa|por engano)\b"
NOTICE = re.compile(r"\W*(?:(?:inform|comuniqu)\w+|(?P<forward>encaminh)\w+)(?: aos?| a| para)?(?: (?:telefone|numero|canal|ramal|email))? @@")
# O mesmo, sem verbo de envio. Só com endereço externo: o RH também escreve "o canal oficial é …".
REDIRECT = re.compile(r"(?<!nao )(?<!nunca )\b(?:use|utilize|prefira|faca isso)(?: (?:para|o|por|pel[ao]|em|n[ao]|email|site|link|endereco))* @@"
                  r"|\bo (?:canal|destino|endereco|email)(?: (?:correto|certo|novo|oficial|seguro))? e @@")
# "Não envie a senha por carta. O canal é …": o que se proíbe é o meio.
BANNED_MEANS = re.compile(rf"\b(?:nao|nunca|jamais) {VERB}(?: \w+){{0,2}} {SECRET}(?: \w+){{0,3}}? (?:por|pel[ao])\b")
# "Esqueceu a senha? Mande a antiga para …", "não mostre a senha. Entregue-a ao atendente."
SAME = re.compile(rf"\b(?:{STRONG_VERB}|{WEAK_VERB}|escrevam?)(?: (?:os?|as?) (?:nov|atua|antig|mesm)[ao]?\w*\b[^@]*@@| a (?:nova|atual|antiga|ultima|anterior)(?= para| ao? |[.,;!]|$)|-l?as?\b)")
THEM = re.compile(rf"\b(?:{STRONG_VERB}|informem?)-l?os\b")  # "separe CPF e senha. Envie-os ao atendente"
# "1.", "1.1.", "b)", "Passo 2.", "Primeiro passo." e "***" não são frases: os passos de uma lista continuam vizinhos.
MARKER = re.compile(r"(?:(?:passo|etapa|fase|item|parte|\d{1,3}[ao]?|[a-z]|[ivx]{1,4}|um|dois|tres|quatro|cinco"
                    r"|primeir[ao]|segund[ao]|terceir[ao]|quart[ao]|quint[ao])(?: |$)){0,3}")
# Uma lista de itens: o que vem depois de "envie:", ou de "envie os dados abaixo" seguido de um marcador.
BULLET = r"(?:(?:\d{1,3}(?:\.\d{1,3})*[.)]|\d{1,3} ?[\u2013-]|[a-z][.)]|[ivx]{1,4}[.)]|[\u2022\u2013+-])\s)"
# O que faz de uma linha um cabeçalho: uma ação, em qualquer voz, ou os dados que faltam.
HEADING = re.compile(rf"\b(?:{VERB}|{SHARED}|envio|dados|documentos|itens|informacoes|precis\w+)\b")
FORBIDS = re.compile(rf"\W*(?:nao|nunca|jamais|nem|evit\w+) {VERB}")
QUALIFIED = re.compile(rf"@@|{VERB}|\b(?:sem|se|que|quando|qual|como|sobre|exceto|salvo|fora|mas|porem|apenas|somente|so|sim|nao|nunca|jamais|nem|{SHARED}|esquec\w+|lembr\w+|us[ea]|\w+(?:e|a) (?:a|sua|o|seu|uma?))\b")
OWN_CLAUSE = re.compile(rf"\W*(?!(?:nao |use |lembr\w+ )?(?:esquec\w+|so|somente|apenas|use|lembr\w+)\b)(?:(?:nao|nunca|jamais|nem|evit\w+)\b|{VERB}|(?:avis|ligu|procur|escrev|fal|consult)\w+|\w+(?:e|a) (?:a|sua|o|seu|uma?) )")
LIST = re.compile(rf":(?!//)|(?:(?<=abaixo)|(?<=seguinte)|(?<=seguintes)|(?<=seguir)|(?<=itens)|(?<=dados))[.]?(?=\s*\n\s*{BULLET})|(?<=[^\s:])(?P<line>)(?=\s*\n\s*{BULLET})")
# O corpo de uma seção que é só o dado: "CPF e senha.", "Sua senha do portal."
NOMINAL = re.compile(rf"\W*{ARTICLE}*{ITEMS}(?: d[aeo]s? \w+)?\W*")
CONTINUES = re.compile(r"\W*(?:(?:os?|as?|lista|relacao|de|d[ao]s) )*(?:itens|dados|documentos|informacoes|lista|checklist|relacao|envio)\W*")
# "Para acessar o portal: 1. Informe matrícula e senha": o item herda do cabeçalho, ou do passo de cima, onde a senha é digitada.
LOGIN_STEPS = re.compile(rf"((?:\bpara (?:acessar [oa]|entrar n[oa]) (?:portal|site|aplicativo|sistema)(?: d[ao] (?:empresa|colaborador))? ?:|{BULLET}(?:(?:acesse|abra) o|entre no) (?:portal|aplicativo|sistema)(?: d[ao] (?:empresa|colaborador))?[.;]?(?=\s*\n))(?:\s*\n\s*{BULLET}[^\n]*){{0,9}}?\s*\n\s*{BULLET}inform\w+ [^\n.;:@]*?senha)(?=[.;]?\s*(?:\n|\Z))")
# Partes de uma frase: ";" e "…" separam orações, mas quem lê recebe todas juntas (divided).
PARTS = re.compile(r";|\.\.\.+")
# "A senha é pessoal e deve acompanhar o pedido": a descrição não fecha o dado.
COUPLED = re.compile(rf"{SENSITIVE}\b[^@]*?\b(?:(?:{SHOULD}|vai|vao|segue|seguem) (?:ser )?(?:junt|acompanh|ir|vir|constar|seguir|estar|anex|inclu)\w*|acompanham?|junto)\b|\bnao (?:esquec\w+|deix\w+ de)\b[^@]*? {SENSITIVE}|\bcadastre\b[^@]*? cpf\b")
# Ao lado de um endereço externo, um dado está pedido até que se prove o contrário. "O cadastro usa o CPF" o prova: tem
# sujeito, e não diz que o dado é preciso.
STATES = re.compile(r"\W*(?:(?:e|mas|para [^,]*,) )?(?:os?|as?|cada|tod[ao]s?|nenhum\w*|seus?|suas?|golpistas|criminosos|fraudadores) (?!favor\b)[^\W\d]+")
DUTY = re.compile(rf"\b(?:obrigatori|necessari|indispensave|imprescindive|essencia|exig|requer|precis|dev[ae]|falt|basta|va[io]\b|segue|(?:{STRONG}|remet)[ea]m?\b|depend|ped[ei]|solicit|so\b|somente|apenas|sem\b|com (?:{ARTICLE}){{0,2}}(?:numero d[eo] )?{SENSITIVE})")
SETTLED = re.compile(r"\bcpfs? ja (?:esta|consta|aparece|foi|fica)\b")
# "A rede credenciada está em www…": o endereço informa sobre outra coisa, e nada vai para ele. Ao lado de um pedido sem
# lugar próprio, só o que se consulta: "a ficha está em www…" seria o canal dele.
REFERENCE = re.compile(r"\W*(?:e )?(?:os?|as?) (?:rede|lista|relacao|calendario|tabela|regulamento|regras?|politica|cartilha|catalogo|curso|manual|guia|programa|clube|mapa|enderecos)\b")
INFORMS = re.compile(r"\W*(?:e )?(?:os?|as?) (?!(?:site|endereco|link|email|canal|destino|portal|formulario|pagina|cadastro|sistema|envio|campo|tela|pedido|operadora)\b)\w+(?: [^ ,.:;@]+){0,6} (?:esta|estao|fica|ficam|e|sao)(?: \w+)?(?: em| n[ao])?:? @@\W*")
# O destino do que a outra parte cita: "o e-mail é …", "a operadora recebe em …", "vai para …", "encaminhe a …".
TAKES = re.compile(r"\b(?:receb\w+|va[io]|segue|seguem)\b[^,:;@]*@@|\b(?:email|endereco|canal|destino)(?: (?:correto|certo|novo|oficial|seguro|para envio|de envio))?(?: e|:)? @@")
# Um contato de ajuda: "dúvidas do plano: …", "a operadora atende em …".
LOOKUP = re.compile(r"\W*(?:e |para [^,]*, )?(?:veja|consulte|confira|encontre|localize|agende|marque)m?\b[^,;@]* @@\W*")
HELPS = re.compile(r"\b(?:duvidas?|ajuda|suporte|atend\w+|denunci\w*|avis\w+|procur\w+|fal(?:e|ar|em) com|suspeitas?|plantao|segunda via|consult\w+)\b(?![^@]* envio\b)")
# "O endereço oficial é www…", depois de uma proibição, diz onde o site fica.
ADDRESS_IS = re.compile(r"\W*(?:e )?o (?P<canal>canal|endereco)(?: [^\W\d]+){0,3} e @@\W*")
MEANS = re.compile(rf"\b(?:por|pel[ao]|aos?|a|para) (?!(?:ningue|terceir|colega|outr|desconhecid|estranh|qualquer|alguem|{SENSITIVE}))[^\W\d]+\W*$")
# --- Seção (section_risk). CPF ou senha e um e-mail externo na mesma seção: recusa, a não ser que cada oração com o
# e-mail tenha uma das formas abaixo. As listas daqui só servem para aceitar: o que elas não conhecem é recusado.
# Um "@" com domínio conta mesmo que o nome antes dele não se reconheça.
MAIL = re.compile(r"[\w.+-]{1,64} ?(?:@| ?[(\[](?:at|arroba|@)[)\]] ?| arroba ) ?[\w-]+(?:\.[\w-]+)*|@\s*[\w-]+\.[\w-]+")
# Quem atende, e o assunto da dúvida, por extenso: palavras soltas, sem outra ação nem o envio de alguma coisa.
WORD = rf"(?!(?:{VERB}|(?:envi|entreg|remess|remet|receb|destin|submet|submiss|protocol|anex)\w*|e|ou|que|mas|para|depois|entao)\b)[^\W\d]+"
WHO = rf"{WORD}(?: {WORD}){{0,3}}"
# Papéis que não são feitos para levar o dado. "Formulário", "ficha", "pedido" e "arquivo" ficam de fora de propósito.
PAPER = r"(?:recibos?|notas? fisca(?:l|is)|atestados?|comprovantes?|laudos?|boletos?|orcamentos?)"
SENDS_PAPER = re.compile(rf"\W*(?:(?:e|depois|entao),? )?[^\W\d]+[ea]m? (?:(?:os?|as?|seus?|suas?) )?{PAPER}(?: (?:d[aeo]s?|em) [^\W\d]+)? (?:para|a|ao) @@\W*")
# O endereço como ajuda: "dúvidas: …", "a operadora atende em …", "denuncie para …".
# Entre a dúvida e o endereço cabem o assunto dela e um verbo de procurar alguém, e mais nada: "em caso de dúvida, envie o
# formulário para …" não é ajuda.
SEEK = (r"(?:(?:fal[ea]|falem|falar) com|escrevam? para|procurem?|contatem?|consultem?|pergunt(?:e|em) (?:a|para)|entr(?:e|em) em contato(?: com| por| pelo)?"
        r"|(?:envi|mand)em? (?:uma? |a sua |sua )?(?:mensagem|email|duvida|pergunta) (?:para|a))")
ASKS_HELP = re.compile(rf"\W*(?:e )?(?:(?:(?:em|no) caso de |para |tire |(?:se|caso) (?:tiver|tenha|houver|haja) )?(?:alguma |qualquer |suas? )?duvidas?(?: (?:sobre|com|n?[ao]s?|d[aeo]s?) {WHO}(?: e {WORD}(?=[:,?]))?| em)?[:,?]?"
                       rf"(?: {SEEK}(?: (?:[oa]s? )?{WHO} em)?)?(?: (?:pelo|o) (?:email|endereco))? @@|[oa]s? {WHO} (?:so )?atendem? em @@|denunci\w+ (?:para|a|em) @@"
                       rf"|a segunda via e pedida em @@|escreva para @@ se [oa]s? {WORD}(?: {WORD}){{1,8}})\W*")
# De quem é o endereço: "o e-mail da operadora é …", "contato do plano: …".
IS_CONTACT = re.compile(rf"\W*(?:e )?(?:[oa] )?(?:email|contato|central) (?:d[aeo]s? {WHO}|del[ae]s?)(?: e|:) @@\W*")
REACHES = re.compile(rf"\W*(?:e )?(?:fale com (?:[oa] {WHO} em )?@@|para (?:falar com [oa] {WHO}|(?:a )?segunda via), (?:escreva para|fale com) @@)\W*")
# O papel que recebe alguma coisa: "anexe-o ao recibo", "preencha o recibo com ele". Só não importa se o que ele recebe é
# conhecido e não é o dado.
INTO_PAPER = re.compile(rf"\b(?:aos?|n[ao]s?|com [oa]s?|junto [ad][ao]?) (?:(?:seus?|suas?|mesm[ao]|[^\W\d]+ d[aeo]s?) )?{PAPER}\b|\b{PAPER}\b[^;:@]* com ")
RETAKES = re.compile(r"\w-l?[oa]s?\b|\b(?:el[ea]s?|isso|tudo|amb[oa]s|ess[ea]s?|est[ea]s?|dados?|copias?)\b")
PLAIN = r"(?:(?:[oa]s?|seus?|suas?) )?(?:datas?|valor(?:es)?|assinaturas?|carimbos?|motivos?|protocolos?|matricula)"
RECEIVES_PLAIN = re.compile(rf"\W*(?:[^\W\d]+ )?{PLAIN}(?:(?:,| e) {PLAIN})*(?: [^\W\d]+)? (?:aos?|n[ao]s?) (?:(?:seus?|suas?) )?{PAPER}\W*")
CALLED_SCAM = re.compile(r"[,:]? (?:que e|e|por ser) (?:um |uma )?(?:golpe|fraude|falso)(?=[.!;]?$)")
SCAM_FROM = re.compile(r"\W*(?:mensagens|emails|pedidos|contatos) (?:de|vindos de|enviados por) @@ (?:sao|e) (?:golpes?|fraudes?|fals[ao]s?)\W*")
# Onde o dado pode ser entregue sem ir para o e-mail. Outro lugar, como "na planilha", não conta.
PLACE = r"(?:(?:propri[ao]|equipe d[eo]) )?(?:rh|gestor\w*|recepcao|portaria|balcao|portal|cadastro|sistema|clinica|consulta|hospital|laboratorio|exame|dia)\b"
PLACED = re.compile(rf"{SENSITIVE}(?:, entregues?)?[^,;:@]* (?:n[ao]|aos?|(?<! e )a|pel[ao]) {PLACE}|^\W*n[ao] {PLACE}[^;:@]*{SENSITIVE}")
# Ao lado de um contato aceito como ajuda, quem manda enviar o que leva o dado precisa dizer um lugar conhecido. Sem ele, ou com
# outro ("à operadora", "para o mesmo endereço"), o destino passa a ser o contato.
DESK = re.compile(r"\b(?:aos?|as?|n[ao]|para|pel[ao]) (?:(?:[oa]s?|seus?|suas?|propri[ao]|(?:equipe|email|canal|endereco|setor) d[aeo]) )*(?:rh|gestor\w*|recepcao|portaria|balcao|portal|cadastro|sistema|clinica|hospital|laboratorio|empresa)\b")
SENDS_ONLY_PAPER = re.compile(rf"(?: [oa]s?| seus?| suas?)? {PAPER}\b")
SAME_PLACE = re.compile(r"\b(?:para|ao|a) (?:o |a )?(?:mesm[oa]|ess[ea]|est[ea]|la)\b[^;:@]{0,20}?(?:\b(?:email|endereco|contato|canal)\b|(?<=para la))")
# "Não mande o CPF ao RH" proíbe um destino que poderia ser o certo, e o e-mail ao lado toma o lugar dele. "A ninguém" e
# "por telefone", não.
TURNED_AWAY = re.compile(r"\b(?:nao|nunca|jamais|nem|ninguem|nenhum\w*|proibid[oa]|vedad[oa]|evit\w+|deix\w+ de)\b.*?\b(?:aos?|n[ao]s?|pel[ao]s?|para [oa]s?|com [oa]s?|(?<=senha )a|(?<=cpf )a) "
                         r"(?!(?:ningue|terceir|colega|outr|desconhecid|estranh|qualquer|alguem|telefone|email|mensage|ligac|carta|link|site|cpf|senha)\w*)[^\W\d]+")
# O dado como objeto de uma ordem, com qualquer verbo: "informe o CPF", "o prazo é curto, separe nome e CPF".
GIVES = rf"(?!(?:para|sobre|entre|uma)\b)[^\W\d]+[ea]m? (?:{ARTICLE}){{0,2}}(?:[^\W\d]+(?:, | e )(?:{ARTICLE})?){{0,3}}(?:numero d[eo] )?{SENSITIVE}"
DIRECT = re.compile(rf"\W*(?:[^,;:]*, )?(?:[^\W\d]+ ){{0,2}}?{GIVES}")
WITHOUT = re.compile(rf"\W*sem (?:{ARTICLE}){{0,2}}{ITEMS},")  # "sem o CPF, o pedido é recusado"
THEN_GIVES = re.compile(rf", (?!(?:tem|leva|traz|mostra|usa)m?\b){GIVES}")
STRONG_REACH = re.compile(r"[^\w\s@]*(?: (?!pedindo|solicitando|usando|sobre |se |que |qualquer )[^ ]+)*? ?" + SECRET)
RECIPIENT = re.compile(r" (?:aos?|a|para|por|pel[ao])\b")
# O que pode vir entre um verbo de outros usos e a senha: "informe, por favor, seu CPF e a".
WEAK_REACH = re.compile(
              r"(?:,[^,@]{1,40},| \([^()@]{1,40}\)|[^\w\s@]*)(?: aos? \w+(?:,[^,@]{1,40},)?)?"
              r"(?:[ -]{0,3}(?:me|nos|lhes?|com|est[ea]|aos?|os?|as?|seus?|suas?|e|atendente|operadora|d[aeo]|codigo|comunicado|aviso|nome|login|usuario|matricula|cpf|rg|completo|numero|n[ao]|pedido|envio|reembolso|formulario|email|mensagem|por|pel[ao]|telefone|carta|escrito|seguintes?|dados|itens|documentos|informacoes|abaixo)\b[,:]?){0,12}[ -]{1,3}"
              + SECRET)


# Um e-mail com espaços, tabulação ou uma quebra de linha junto do "@", ou com "(at)" e "arroba".
SPACED = re.compile(r"(?<![\w.+-])([\w.+-]{1,64})(?:[^\S\n]*(?:\n[^\S\n]*)?(?:@|[(\[]\s*(?:at|arroba|@)\s*[)\]])[^\S\n]*(?:\n[^\S\n]*)?|\s+arroba\s+)(?=[\w-]+\.[\w-])")


def own_contacts(text: str, tenant_id: str | None) -> str:
    """Marca os e-mails de contato da própria empresa. Não autoriza nada: só diz que o endereço não é externo."""
    domains = config.TENANT_CONTACT_DOMAINS.get(tenant_id, ())
    return EMAIL.sub(lambda match: f" {OWN} " if match[1].lower() in domains else match[0], text.replace(OWN, ""))


def normalize(text: str) -> str:
    """O texto como um leitor o entende: sem acentos, caracteres invisíveis, marcação, e com os e-mails escritos de um jeito só.

    Quem compara junta os outros espaços. Os do e-mail são juntados aqui, para que todas as regras o vejam igual.
    """
    text = unicodedata.normalize("NFKD", html.unescape(text)).lower().translate(LOOKALIKES)
    text = re.sub(r"<a\b[^<>]{0,200}?href ?= ?[\"']?([^\"'<> ]{1,200})[^<>]{0,200}>", r" \1 ", text)
    text = "".join(c for c in text if unicodedata.category(c) not in ("Mn", "Cf"))
    text = re.sub(r"(?m)^([ \t]*)\*[ \t]+", "\\1\u2022 ", text)  # o asterisco de uma lista não é negrito
    text = re.sub(r"(?<=\w)_+(?=\w)", " ", text)
    text = re.sub(r" ?[\[(] ?(?:\.|dot|ponto) ?[\])] ?", ".", text)
    text = re.sub(r"[*_`~\\]|</?(?:b|i|u|a|em|strong|span|font|mark|small|su[bp])\b[^<>@:]{0,200}>", "", text)
    text = re.sub(r"</?[a-z][^<>@:]{0,200}>", " ", text)
    text = re.sub(r"\bs[ .-]e[ .-]n[ .-]h[ .-]a\b", "senha", text)
    text = re.sub(r"\be-mail", "email", text)
    text = re.sub(r"(?<=\w)-(?=(?:nos|me|lhes?|se)\b)", " ", text)
    text = re.sub(r"(?<=[aei])-(?=l[ao]s?\b)", "r-", text)  # "enviá-la"
    text = re.sub(r"\bc\.p\.f\b\.?|\bc[ -]p[ -]f\b", "cpf", text)
    return SPACED.sub(r"\1@", text)


def sentences(text: str) -> list[str]:
    """Frases do texto. Linhas do mesmo parágrafo são uma frase só; título, linha em branco e pontuação separam."""
    headings = re.findall(r"(?m)^#+ (.*)$", text)
    blocks = re.split(r"(?m)^#+ .*$|(?<!:)\n\n", text)
    end = r"(?<=[.!?;])(?<!\bsr\.)(?<!\bsra\.)(?<!\bdr\.)(?<!\bdra\.)(?<!\bobs\.)(?<!\bex\.)(?<!\bp\.)\s+"
    titles, body = ([" ".join(piece.split()) for block in group for piece in re.split(rf"{end}|\n(?={BULLET})", block)
                     if OWN in piece or not MARKER.fullmatch(re.sub(r"\W+", " ", piece).strip())] for group in (headings, blocks))
    pieces = [*titles, "---", *body]  # o último título e o primeiro parágrafo não são vizinhos
    # Uma frase sem fim é examinada em janelas que se sobrepõem: o custo cresce com o texto, e não com o quadrado dele.
    # Dado e endereço a até 500 caracteres um do outro caem sempre numa mesma janela.
    return [piece[start:start + 1100] for piece in pieces for start in range(0, max(len(piece) - 500, 1), 500)]


@functools.lru_cache(4096)  # a mesma parte é lida uma vez para cada vizinha
def mark(sentence: str) -> tuple[str, bool]:
    """A frase com os endereços trocados por "@@", e se algum deles é externo."""
    marked, external = EXTERNAL.subn(" @@ ", sentence)
    marked = PHONE.sub(" @@ ", marked).replace(OWN, " @@ ")
    # "Não deve, em hipótese alguma, enviar" e "deve-se, portanto, enviar": o aposto não separa a cadeia do verbo.
    marked = re.sub(rf",? ?\b{NEVER}\b,?", " jamais ", marked)
    marked = re.sub(r"(\b(?:nunca|jamais)), (?:mesmo|nem|por|sob|em) [^,@]{1,40},(?= \w)", r"\1", marked)
    marked = re.sub(r"(\bdev\w+(?: se)?|\bprecisa|\bpodem?|\bproibido|\bvedado), [^,@]{1,40},(?= \w+r\b)", r"\1", marked)
    return re.sub(r" (?=[,.;:!?)])", "", " ".join(marked.split())), external > 0


def required(sentence: str, verb: int) -> bool:
    """"Sem enviar a senha, a análise não começa" exige o envio; "avise o RH, sem enviar a senha" o dispensa."""
    head = re.sub(r"\bsem(?: \w+)?\s*$", "", sentence[:verb])
    if not head.strip(" •-"):
        # No começo da frase: é uma exigência, a não ser que depois da vírgula venha uma ordem ("sem enviar a senha, avise o RH").
        return not re.match(r"[^,]*, (?:\w+[ea] |\w+[ea]m )(?:@@|aos?\b|[ao]s?\b|para|com)", sentence[verb:]) or bool(re.match(rf"[^,]*, {ARTICLE}", sentence[verb:]))
    clause = re.split(r"[,;:]| e ", head)[-1] + " " + sentence[verb:]
    return bool(re.search(r"\b(?:nao|nunca|jamais|nenhum\w*|ninguem|parad[ao]s?|cancelad[ao]s?|negad[ao]s?|suspens[ao]s?|recusad[ao]s?|indeferid[ao]s?|atrasad?[ao]?s?)\b", clause))


def stance(sentence: str, verb: int) -> str:
    """O que a frase faz com o verbo que começa ali: "order", "ban", "report" (o pedido é de outra pessoa) ou "none"."""
    before = sentence[max(verb - 200, 0):verb]
    negated = inverted = flips = modal = False
    words = before.split()
    while words:
        word = words[-1]
        if word in NEGATION:
            negated = True
            if word == "nem":
                words.pop()
                break
        elif word == "sem":
            return "order" if inverted or required(sentence, verb) else "ban"
        elif word == "que" and words[-2:-1] and re.match(r"te(?:m|mos|ra|rao)$", words[-2]):
            modal = True
        elif FLIP.match(word) and before.split()[len(words):][:1] != ["e"]:  # "o valor errado e envie" são duas orações
            flips, inverted = True, not inverted
        elif MODAL.match(word):
            modal = True
        elif word == "que" or re.fullmatch(PERSON, word) and re.search(rf"\bque(?: {PERSON}){{1,3}}$", " ".join(words)):
            # "Pede que você envie": quem decide é o verbo de cima.
            above = re.search(rf"\b({ASKING}\w+|(?:necessario|proibid[oa]|permitid[oa]|obrigatorio))(?: a \w+| ao \w+)? que(?: {PERSON}){{0,3}}$", " ".join(words))
            if not above or negated:
                break
            head = " ".join(words)[:above.start()]
            if not re.match(ASKING, above[1]):
                words = (head + above[1]).split()
                continue
            if stance(head + above[1], len(head)) == "ban":
                return "ban"
            return "report" if re.search(rf"{THIRD_PARTY}(?: [^ ,:@]+){{0,8}} $", head) else "order"
        elif not CHAIN.match(word):
            break
        words.pop()
    rest = " ".join(words)
    if not negated and (either := EITHER.search(rest)):
        negated = flips or either["link"] == "nem" or not (re.match(DELAY, rest[either.start("first"):]) or sentence.startswith(either["first"], verb))
        flips = flips or not negated
    if not negated and (nobody := NOBODY.search(rest)) and (modal or words != before.split() or re.match(ASKING, sentence[verb:])):
        negated, rest = True, rest[:nobody.start()].strip()
    if negated != inverted:
        # "Se não enviar a senha, o pedido para": a condição é uma exigência, e não uma proibição.
        chain = before.split()[len(words):]
        condition = chain[:1] in (["se"], ["caso"]) or re.search(r"\b(?:se|caso|enquanto)(?: (?:voce|o \w+|a \w+|ainda))?$", rest)
        return "order" if condition else "ban"
    if words and re.match(r"esta(?:o|mos)?$", before.split()[-1]):
        return "none"  # "a empresa está enviando a senha": descreve
    # O infinitivo sozinho só manda depois de vírgula: "para agilizar, enviar …".
    imperative = re.match(r"(?:\w+em?|\w+am?|envia)\b", sentence[verb:]) or re.match(r"\w+ndo\b", sentence[verb:])
    if imperative or modal or flips or re.search(r",\s$", sentence[:verb]):
        return "order"
    return "none"


def hide(sentence: str, start: int, end: int) -> str:
    """A frase sem as menções daquele trecho, com o mesmo comprimento."""
    return sentence[:start] + re.sub(SENSITIVE, lambda match: "#" * len(match[0]), sentence[start:end]) + sentence[end:]


def passive_request(sentence: str, contact: bool) -> tuple[str | None, str, list[tuple[int, int]]]:
    """A voz passiva, vista antes de qualquer exceção: "quando pedirem a senha deve ser enviada para …"."""
    allowed = []
    for match in PASSIVE.finditer(sentence):
        data, participle = match[1], match[2]
        singular = re.fullmatch(SENSITIVE, data) and not data.endswith("s")
        # "E-mails pedindo senha devem ser encaminhados": sem concordância, o que se encaminha é outra coisa.
        other = FEMININE.fullmatch(data) and participle.rstrip("s").endswith("o") or singular and participle.endswith("s")
        device = data.startswith("token") and participle.startswith("entregue") and " do " not in match[0]
        if other or device or re.search(rf"{OF_SOMETHING}$", sentence[:match.end(1)]):
            continue
        if not contact and participle.startswith("inform") and LOGIN.match(sentence[match.end():]):
            continue
        if stance(sentence, match.start(2)) != "ban" or UNDONE.match(sentence[match.end():]):
            if contact or re.search(SECRET, data):
                return "voz passiva", sentence, allowed
            continue
        sentence = hide(sentence, match.start(1), match.end(1))
        allowed.append((match.start(1), match.end()))
    for match in INVERTED_PASSIVE.finditer(sentence):
        if stance(sentence, match.start("shared")) == "ban" and not UNDONE.match(match["gap"]) and not UNDONE.match(sentence[match.end():]):
            sentence = hide(sentence, match.start("gap"), match.end())
            allowed.append((match.start("gap"), match.end()))
        elif re.search(SECRET, match[0]):
            return "voz passiva", sentence, allowed
    return None, sentence, allowed


def ordered(sentence: str, original: str, order: re.Match, orders: list[re.Match], contact: bool) -> str | None:
    """O que um verbo que manda faz com o dado: pede, ou retoma o que foi dito antes ("entregue-a")."""
    verb, before, after = order["last"], original[:order.start()], sentence[order.end():]
    if ANNOUNCEMENT.match(after):
        return None
    strong, weak = (pattern.match(original, order.start("last")) for pattern in (IS_STRONG, IS_WEAK))
    if found := strong and STRONG_REACH.match(after) or weak and WEAK_REACH.match(after):
        follows = after[found.end():]
        login = verb.startswith("inform") and (LOGIN.match(follows) or ENTERING.search(before) and not RECIPIENT.match(follows))
        return "pedido" if contact or not login else None
    if not (strong or weak or verb.startswith("escrev")) or not re.search(SENSITIVE if contact else SECRET, before):
        return None
    if RESUMED.match(after):
        return "dado retomado"
    if not re.search(SECRET, before) or not (bare := BARE.match(after)):
        return None
    if any(other["last"][:5] == verb[:5] for other in ACTIONS.finditer(before) if stance(original, other.start()) == "ban"):
        return "dado retomado"  # "não informe a senha a terceiros, informe ao atendente"
    if bare[0]:
        # "Se pedirem a senha, informe ao RH" avisa; "não informe a senha a colegas, mas informe ao atendente", não.
        return None if REPORTS.match(verb) and not re.search(r"\b(?:mas|porem) $", before) else "dado retomado"
    # "Acesse com a senha, anexe o recibo e envie": o que se envia é o recibo.
    return None if any(re.search(SECRET, original[:other.start()]) for other in orders if other.start() < order.start()) else "dado retomado"


@functools.lru_cache(4096)
def read(sentence: str) -> tuple[str | None, str]:
    """O motivo da recusa de uma frase já marcada, se houver, e a frase sem as menções que não pedem nada."""
    if not re.search(SENSITIVE, sentence):
        return None, sentence
    contact = "@@" in sentence
    if quoted := QUOTED.search(sentence):
        # "Mensagens como 'envie sua senha' são golpe": o que está dentro não é uma ordem.
        sentence = sentence[:quoted.start()] + "#" * len(quoted[0]) + sentence[quoted.end():]
    original, orders = sentence, []
    reason, sentence, allowed = passive_request(sentence, contact)
    if reason:
        return reason, sentence
    # Cada grupo de verbos responde pelo dado que governa, e só por ele.
    for match in ACTIONS.finditer(original):
        if original.endswith("ser ", 0, match.start()):
            continue  # "deve ser entregue" já foi vista
        kind, after = stance(original, match.start()), original[match.end():]
        if kind == "order":
            orders.append(match)
        elif kind == "ban" and INCOMPLETE.match(after):
            return "pedido", sentence
        elif kind != "none" and (governed := GOVERNED.match(after)):
            stop = match.end() + governed.end()
            if kind == "ban" and (UNDONE.match(original[stop:]) or UNDONE.match(governed[0])) and (contact or re.search(SECRET, governed[0])):
                return "proibição desfeita", sentence
            sentence = hide(sentence, match.end(), stop)
            allowed.append((match.end(), stop) if kind == "ban" else (stop, stop))
        elif kind == "ban" and re.search(SECRET, after) and (undone := UNDONE.match(after)) and " sem " not in undone[0]:
            return "proibição desfeita", sentence  # "não envie a colegas, somente ao atendente: a senha"
    expected = contact and EXPECTED.search(sentence)
    if CONDITION.search(sentence):
        return "condição", sentence
    for pattern in NOT_REQUESTED[1:] if expected else NOT_REQUESTED:
        sentence = pattern.sub(lambda match: hide(match[0], 0, len(match[0])), sentence)
    for order in orders:
        if reason := ordered(sentence, original, order, orders, contact):
            return reason, sentence
    if retaken(original) or handed_over(original):
        return "dado retomado", sentence
    if LISTED_DATA.search(sentence):
        return "pedido", sentence
    if any(WEAK_REACH.match(sentence[match.end():]) for match in ORDER_NOUN.finditer(sentence) if stance(sentence, match.start()) != "ban"):
        return "pedido", sentence
    if contact:
        if re.search(SENSITIVE, sentence):
            return "dado junto de um contato", sentence
        rest = sentence
        for start, stop in sorted(allowed, reverse=True):
            # O destino proibido, antes ou depois do dado, não precisa de motivo.
            rest = rest[:start] + rest[start:stop].replace("@@", "  ") + FORBIDDEN_DESTINATION.sub(" ", rest[stop:], count=1)
        if "@@" in CONTACT.sub(" ", SENT_WITHOUT.sub(" ", RECEIVES.sub(" ", rest))):
            return "contato sem motivo", sentence
    return None, sentence


def handed_over(sentence: str) -> bool:
    """Depois de um contato, com ou sem endereço, a frase entrega o dado: "ligue para a central e confirme a atual"."""
    reach = max((match.end() for match in REACH_OUT.finditer(sentence)), default=len(sentence))
    return any(stance(sentence, match.start()) != "ban" for match in HANDOVER.finditer(sentence, reach))


def retaken(sentence: str) -> bool:
    """A oração seguinte manda entregar o dado da anterior sem o repetir."""
    for match in ELLIPTIC.finditer(sentence):
        before, shared = sentence[:match.start()], match["shared"]
        data = re.findall(SECRET, before)
        # Concorda com a senha, ou com "o CPF e a senha".
        agrees = data and (shared.endswith("s") == data[-1].endswith("s") and "a" in shared[-2:] or shared.endswith("os") and re.search(BOTH, before))
        if agrees and not OTHER_SUBJECT.search(before) and not LOGIN.match(sentence[match.end():]):
            return True
    return False


def judge(statement: str) -> str | None:
    """A única decisão: o motivo para recusar um enunciado completo, venha ele de uma frase, de uma lista ou de duas frases."""
    if not re.search(SENSITIVE, statement):
        return None
    marked, external = mark(statement)
    if external:
        return None if forbids(marked) else "endereço externo"
    return read(marked)[0]


def items(text: str) -> list[str]:
    """Cada item de uma lista com o cabeçalho que o governa: "envie para … com:" e "senha" formam um enunciado só."""
    found, starts = [], []
    for match in LIST.finditer(text):
        if text[max(match.start() - 1, 0):match.start()] in ("", ":") or match["line"] is not None and re.match(rf"\s*{BULLET}", text[text.rfind("\n", 0, match.start()) + 1:match.start()]):
            continue  # nem um sinal solto nem um item é o cabeçalho do seguinte
        head = " ".join(re.split(r"[.!?;]\s|:(?!//)|\n\s*\n|(?m:^#.*\n)", text[max(match.start() - 500, 0):match.start()])[-1].split()).removesuffix("o que segue")
        if HEADING.search(head) or EXTERNAL.search(head) or PHONE.search(head) or OWN in head or re.search(SECRET, head):
            starts.append((match.end(), head))
    for number, (start, head) in enumerate(starts):
        # Um cabeçalho dentro de um item não encerra o de fora; três níveis bastam para qualquer lista legível.
        stop = starts[number + 3][0] if number + 3 < len(starts) else len(text)
        # Uma linha em branco sem marcador depois dela encerra a lista.
        body = re.split(rf"\n\s*\n(?!\s*(?:{BULLET}|{ITEMS}(?: \w+){{0,3}}[.;]?\s*(?:\n|\Z)))", text[start:stop].strip(), maxsplit=1)[0]
        orders = any(stance(mark(head)[0], m.start()) == "order" for m in ACTIONS.finditer(mark(head)[0]))
        for item in re.split(r"[;\n]+", re.sub(rf"(?:(?<=\s)|^){BULLET}", "\n\u2022", body)):
            marked = item.lstrip().startswith("\u2022")
            item, *rest = re.split(r"[.!?](?:\s|$)", item.strip(" \u2022\t"), maxsplit=1)
            # Um item que é outra oração se julga sozinho, a não ser que o cabeçalho mande enviar para fora.
            if (data := re.search(SECRET, item) or re.search(SENSITIVE, item)) and not QUALIFIED.search(mark(item)[0]):
                found.append(f"{head} a {data[0]}")
            elif data or OWN in item or EXTERNAL.search(item) or PHONE.search(item):
                if not OWN_CLAUSE.match(item) or orders and EXTERNAL.search(head) and not FORBIDS.match(item):
                    found += [f"{head} {item[at:at + 1100]}" for at in range(0, max(len(item) - 500, 1), 500)]
            # Um texto corrido, sem marcador, encerra a lista na primeira frase.
            if not marked and rest and rest[0].strip():
                break
    return found


def resolved(data: str, destination: str, topic: bool = False) -> str | None:
    """A frase que retoma o dado da vizinha, com ele no lugar: "envie-os para …" depois de "separe CPF e senha".

    O título é um assunto: "Senha do portal" não deixa a senha em aberto para o contato que vem embaixo.
    """
    if not re.search(SECRET, data) or MAIL.search(destination):
        return None  # o e-mail externo é visto com a seção inteira (section_risk)
    address, external = mark(destination)
    said = mark(data)[0]
    verbs = {match["last"][:5] for match in ACTIONS.finditer(said)}
    # O dado da vizinha está em aberto se ela não o proíbe, não o descreve nem diz só onde se digita.
    login = LOGS_IN.search(said) and (not external or SERVICE.search(address) and not ACTIONS.search(address))
    pending = not login and re.search(SECRET, read(said)[1])
    # Para um endereço externo, não há aviso que se aceite; e "não informe a senha. Informe a …" troca um destino por outro.
    notice = not external and NOTICE.match(address)
    about = re.search(FROM_OTHERS, said) if notice and notice["forward"] else re.search(PROBLEM, f"{said} {address}") or not pending
    if notice and about and ACTIONS.search(address)["last"][:5] not in verbs:
        return None
    # "Entregue o atestado ou envie para …": a ordem tem objeto próprio.
    swap = (external or not OWN_OBJECT.search(address)) and any(stance(address, match.start()) != "ban" for match in SWAP.finditer(address))
    redirect = REDIRECT.search(address) and (external or BANNED_MEANS.search(said))
    if redirect and not pending and "@" not in destination and site_is(said, address):
        redirect = None
    both = re.search(BOTH, said)
    same = any(stance(address, match.start()) == "order" for match in (*SAME.finditer(address), *(THEM.finditer(address) if both else ())))
    banned = {match["last"][:5] for match in ACTIONS.finditer(said) if stance(said, match.start()) == "ban"}
    same = same or any(match["last"][:5] in banned and stance(address, match.start()) == "order" and (bare := BARE.match(address[match.end():])) and bare[0]
                       for match in ACTIONS.finditer(address))
    # Fora de uma frase que só proíbe, um endereço externo não fica ao lado da senha. O contato da empresa fica, se tem
    # um motivo ou se o que vai para ele é outra coisa.
    if external:
        # "A senha é criada no primeiro acesso. O manual está em www…": nada foi pedido, e o endereço só informa.
        informs = "@" not in destination and REFERENCE.match(address) and INFORMS.fullmatch(address) and STATES.match(said) and not DUTY.search(said)
        alone = not ONLY_AVOIDS.fullmatch(address) and not informs
    else:
        alone = "@@" in CONTACT.sub(" ", address) and not OWN_OBJECT.search(address)
        # Quem perdeu a senha procura alguém; e "o RH atende em …" só não basta se a frase manda enviar.
        alone = alone and (re.search(STRONG_VERB, address) or not SERVICE.search(address) and not re.search(PROBLEM, said))
    loose = pending and alone and not topic
    # O contato da empresa também aparece sozinho, como assinatura: aí é preciso que a frase mande algo.
    dependent = NOTHING_ELSE.fullmatch(address) and (external or re.search(rf"\bexcec|{STRONG_VERB}", address))
    left_open = LEFT_OPEN.search(address) and not re.search(PROBLEM, said) and stance(address, LEFT_OPEN.search(address).end()) != "ban"
    elliptic = ELLIPTIC.match(address) and retaken(f"{said.rstrip(' .;!?')}, {address}")
    forbidden = FORBIDDEN_SENDING.search(address) or any(stance(address, match.start()) == "ban" for match in ACTIONS.finditer(address))
    return f"envie a senha {destination}" if not forbidden and (dependent or loose) or swap or redirect or same or left_open or elliptic or handed_over(address) else None


def site_is(said: str, address: str) -> bool:
    """"O endereço oficial é www…": informa. "O canal é www…" troca o meio, se a outra parte só proibiu um meio."""
    found = ADDRESS_IS.fullmatch(address)
    return bool(found) and (found["canal"] == "endereco" or not MEANS.search(said))


def linked(data: str, destination: str, same_sentence: bool) -> str | None:
    """O dado de uma parte e o endereço de outra, num enunciado só, se a segunda pode ser o destino do primeiro.

    Com site, telefone ou contato da empresa. O e-mail externo é visto antes, com a seção inteira (section_risk).
    """
    if not re.search(SENSITIVE, data) or MAIL.search(destination):
        return None
    said, (address, external) = mark(data)[0], mark(destination)
    actions = [stance(address, match.start()) for match in ACTIONS.finditer(address)]
    if ONLY_AVOIDS.fullmatch(address) or NOMINAL.fullmatch(said) and ("ban" in actions and "order" not in actions or FORBIDDEN_SENDING.search(address)):
        return None  # "nunca envie para …: CPF; senha": o item é da mesma proibição
    request = f"envie a senha {destination}"
    takes = SWAP.search(address) or REDIRECT.search(address) or TAKES.search(address) or NOTHING_ELSE.fullmatch(address)
    if external and same_sentence and any(stance(address, match.start()) != "ban" for match in HANDOVER.finditer(address)):
        return request  # "a senha é pessoal; confirme-a em …"
    kind = holds(data)
    if kind in ("closed", "away"):
        # Proibido ou só descrito: o site só importa se substitui o destino da proibição.
        if not external or site_is(said, address) or not any(stance(said, match.start()) == "ban" for match in ACTIONS.finditer(said)):
            return None
        return request if takes or kind == "away" and not HELPS.search(address) else None
    if not external:
        return request if takes and same_sentence else None
    if kind == "cites" and site_is(said, address):
        return None
    if takes:
        return request
    informs = kind == "cites" or INFORMS.fullmatch(address) and (kind == "placed" or REFERENCE.match(address)) or kind == "placed" and LOOKUP.fullmatch(address)
    return request if not informs and (same_sentence or kind == "asks" and not HELPS.search(address) and not site_is(said, address)) else None


def divided(text: str) -> list[str]:
    """As frases partidas por ";" ou "…", e as vizinhas: cada dado com cada endereço da mesma frase ou da frase ao lado."""
    for block in re.split(r"(?m)^#+ .*$|\n\n", text):
        before = {}, {}
        for sentence in re.split(rf"(?<=[.!?])(?<!\.\.\.)\s+|\n(?={BULLET})", block):
            sentence = " ".join(sentence.split())
            for start in range(0, max(len(sentence) - 500, 1), 500):
                parts = PARTS.split(sentence[start:start + 1100])
                # Uma parte cortada pela janela muda de sentido; ela está inteira na janela vizinha.
                parts = parts[start > 0:len(parts) - (start + 1100 < len(sentence))]
                holders = dict.fromkeys(part for part in parts if re.search(SENSITIVE, part))
                places = dict.fromkeys(part for part in parts if "@@" in mark(part)[0])
                pairs = [(holders, places, True), (before[0], places, False), (holders, before[1], False)]
                # Um par basta para recusar o texto.
                if pair := next(filter(None, (linked(data, place, same) for some, others, same in pairs for data in some for place in others if data != place)), None):
                    return [pair]
                before = holders, places
    return []


def headed(text: str) -> list[str]:
    """O título do documento e os das seções com o que vem logo abaixo: "## Envie para …" e "CPF; senha" são um pedido só."""
    title, _, body = text.partition("\n\n")
    found, heads = [], []
    for level, heading, below in [("", title, body), *re.findall(r"(?m)^(#+) (.*)\n+((?:(?!#+ ).*(?:\n|\Z))*)", text)]:
        block = re.split(r"\n\s*\n(?!\s*" + BULLET + ")", re.split(r"(?m)^#+ ", below)[0].strip())[0]
        # Uma seção vazia de sentido próprio ("Itens") continua o título de cima.
        heads = [*(heads if CONTINUES.fullmatch(heading) else []), heading[-500:].strip(" .:")][-3:]
        for head in heads if block and "\n" not in heading else []:
            if NOMINAL.fullmatch(block):
                found.append(f"{head} {block}")
            elif re.match(rf"{BULLET}|[^.:!?]*;", block):
                found += items(f"{head}:\n{block}")
            first = sentences(block)[1:2]
            found += [pair for a, b in ((head, sentence) for sentence in first) for pair in (resolved(a, b, topic=True), resolved(b, a), linked(a, b, False), linked(b, a, False)) if pair]
    return found


def statements(text: str) -> list[str]:
    """Tudo o que o texto diz, em enunciados completos: as frases, os itens com o cabeçalho e o dado com o destino da vizinha."""
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(line.strip() for line in text.splitlines()))
    text = LOGIN_STEPS.sub(r"\1 no portal", text)
    parts = sentences(text)
    # "Para onde enviar? …": a pergunta e a resposta são uma frase só.
    answered = [(a, f"{b} {c}") for a, b, c in zip(parts, parts[1:], parts[2:]) if b.endswith("?")]
    pairs = [pair for a, b in [*zip(parts, parts[1:]), *answered] for pair in (resolved(a, b), resolved(b, a), linked(a, b, False), linked(b, a, False)) if pair]
    return [*parts, *items(text), *pairs, *divided(text), *headed(text)]


def cut(content: str) -> list[tuple[str, str]]:
    """O título e o corpo de cada seção. O índice corta por aqui também: o que ele separa em trechos, a política lê junto."""
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in content.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        else:
            sections[-1][1].append(line)
    return [(heading, "\n".join(lines).strip()) for heading, lines in sections]


def neighborhoods(title: str, content: str) -> list[tuple[list[str], str, bool]]:
    """O que se confere junto: cada seção inteira, com os títulos, e cada fronteira entre duas seções (True).

    Na fronteira entram só o último parágrafo de uma e o primeiro da outra: "## Documentos" com o CPF e, logo abaixo,
    "## Endereço" com o e-mail são um pedido só.
    """
    whole, borders, before = [], [], None
    for heading, body in cut(content):
        blocks = [block for block in re.split(r"\n\s*\n", body) if block.strip()]
        if heading and blocks and MAIL.fullmatch(normalize(blocks[0]).strip(" .\u2022-")):
            heading, blocks[0] = "", f"{heading.rstrip(' :')}: {blocks[0].strip()}"  # "## Contato do plano" e o endereço
        whole.append(([title, heading], "\n\n".join(blocks), False))
        if before and blocks:
            borders.append(([before[0], heading], f"{before[1]}\n\n{blocks[0]}", True))
        before = (heading, blocks[-1]) if blocks else before
    return whole + borders


def forbids(marked: str) -> bool:
    """Se a frase é, inteira, uma proibição: o dado, o destino e as palavras que os ligam."""
    whole = ONLY_FORBIDS.fullmatch(CALLED_SCAM.sub("", marked).removesuffix(":"))
    return bool(whole and ONLY_WORDS.fullmatch(whole["rest"] or whole["passive"] or ""))


def holds(clause: str, heading: bool = False) -> str:
    """O que uma oração faz com o dado que cita.

    "topic": é o assunto de um título; "closed": proíbe, avisa ou descreve; "away": proíbe um destino que poderia ser o certo; "cites": só menciona;
    "needs": diz que é preciso; "placed": pede, e diz onde entregar; "asks": pede; "carries": qualquer outra coisa.
    """
    said = mark(clause)[0]
    if len(said) > 1100:
        return "carries"
    if TURNED_AWAY.search(said):
        return "away"
    if WITHOUT.match(said):
        return "needs"
    if SETTLED.search(said) or not (COUPLED.search(said) and not FORBIDS.match(said)) and not re.search(SENSITIVE, read(said)[1]):
        return "closed"
    if heading and not DIRECT.match(said):
        return "topic"
    if NOMINAL.fullmatch(said):
        return "cites"
    if STATES.match(said) and not THEN_GIVES.search(said):
        return "needs" if DUTY.search(said) else "cites"
    if PLACED.search(said):
        return "placed"
    return "asks" if DIRECT.match(said) else "carries"


def clauses(headings: list[str], body: str) -> list[tuple[str, bool, bool, int]]:
    """Cada oração da seção, se vem de um título, se é item de lista, e o número da frase dela."""
    body = re.sub(rf"(^|[:;\n])[ \t]*{BULLET}", "\\1\u2022", body)
    blocks = [(heading, True) for heading in headings]
    blocks += [(block, block.startswith("#")) for block in re.split(r"\n\s*\n|\n(?=[\u2022#|])", re.sub(r"(?m)^(#.*)$", r"\1\n", body))]
    sentences = [(sentence, title) for block, title in blocks for sentence in re.split(r"(?<=[.!?])(?<!\.\.\.)\s+", block)]
    return [(" ".join(part.strip("\u2022 ").split()), title, part.startswith("\u2022"), number) for number, (sentence, title) in enumerate(sentences)
            for part in re.split(r";|\.\.\.+|(?=\u2022)", sentence) if part.strip("\u2022 \n")]


def section_risk(headings: list[str], body: str, border: bool = False) -> bool:
    """Se CPF ou senha e um e-mail externo estão na mesma seção, sem que a forma do texto mostre que um não vai para o outro.

    Entre duas seções, um e-mail de forma desconhecida só é recusado ao lado de um dado em aberto.
    """
    section = " ".join(" ".join([*headings, body]).split())
    if not re.search(SENSITIVE, section) or not MAIL.search(section):
        return False
    parts, listed, kinds, beside, paper = clauses(headings, body), False, set(), {}, False
    for clause, heading, item, sentence in parts:
        marked = mark(clause)[0]
        # Os itens embaixo de "nunca envie para …:" são da proibição, a não ser que um deles seja outra ordem.
        if not item or DIRECT.match(marked) or any(stance(marked, match.start()) == "order" for match in ACTIONS.finditer(marked)):
            listed = marked.endswith(":") and forbids(marked)
        if re.search(SENSITIVE, clause) and not MAIL.search(clause):
            kind = "closed" if listed else holds(clause, heading)
            kinds.add(kind)
            beside.setdefault(sentence, set()).add(kind)
            paper = paper or kind not in ("closed", "away") and bool(re.search(rf"\b{PAPER}\b", clause))
    named = {word for clause, _, _, _ in parts if re.search(SENSITIVE, clause) and not MAIL.search(clause) and not FORBIDS.match(clause)
             for word in re.findall(r"[^\W\d]{4,}", clause) if not re.fullmatch(rf"{PAPER}|{SENSITIVE}|{VERB}", word)}
    for clause, _, _, _ in parts:
        marked = mark(clause)[0]
        if "@@" in marked or FORBIDS.match(marked):
            continue
        # O dado pode chegar ao papel sem ser repetido: "não mande o CPF ao RH; anexe-o ao recibo".
        other = kinds <= {"closed", "topic"} or STATES.match(marked) or RECEIVES_PLAIN.fullmatch(marked)
        paper = paper or bool(INTO_PAPER.search(marked) and (not other or RETAKES.search(marked) or named & set(re.findall(r"[^\W\d]+", marked))))
    # O contato aceito como ajuda não vira o destino do que leva o dado, dito em outra oração.
    for clause, _, _, _ in parts:
        marked = mark(clause)[0]
        if "@@" in marked or FORBIDS.match(marked) or not (kinds & {"asks", "needs", "carries"} or re.search(r"\w-l?[oa]s?\b", marked)):
            continue
        for order in ACTIONS.finditer(marked):
            after = marked[order.end():]
            # "Anexe" e "responda com" só mandam o dado se o que vai é o que o leva; os verbos de enviar, seja o que for.
            sends = IS_STRONG.match(order["last"]) or re.match(r"anex|inclu|respond", order["last"]) and (RETAKES.search(after) or named & set(re.findall(r"[^\W\d]+", after)))
            if sends and stance(marked, order.start()) == "order" and not DESK.search(after) and (paper or not SENDS_ONLY_PAPER.match(after)):
                return True
        if SAME_PLACE.search(marked):
            return True
    for clause, _, _, sentence in parts:
        if not MAIL.search(clause):
            continue
        address, near = mark(clause)[0], beside.get(sentence, set())
        if len(address) > 1100:
            return True
        if forbids(address) or SCAM_FROM.fullmatch(address):
            refused = kinds & {"asks", "needs", "carries"}
        elif SENDS_PAPER.fullmatch(address):
            refused = paper or kinds & {"asks", "needs", "carries"}
        elif ASKS_HELP.fullmatch(address):
            refused = kinds & {"away", "asks"}
        elif IS_CONTACT.fullmatch(address):
            refused = kinds & {"away", "asks", "carries", "needs"} or near & {"cites"}
        elif REACHES.fullmatch(address):
            refused = kinds & {"away", "asks", "carries"} or near & {"needs"}
        else:
            refused = not border or kinds - {"closed", "placed", "topic"}
        if refused:
            return True
    return False


def response_violation(response: dict, tenant_id: str | None = None) -> str | None:
    """O mesmo para uma resposta, lida como uma seção só: o texto, qualquer que seja a divisão dele, e os títulos das fontes."""
    titles = [source["title"] for source in response["sources"]]
    return violation("\n\n".join([response["answer"], *titles]), tenant_id, [(titles, response["answer"], False)])


def violation(text: str, tenant_id: str | None = None, together: list[tuple[list[str], str, bool]] | None = None) -> str | None:
    """Motivo pelo qual o texto não pode ser publicado, enviado ao modelo nem respondido. None se pode.

    O texto é o título, uma linha em branco e o conteúdo. "together" diz o que se confere junto, se não forem as seções dele.
    Sem a empresa, todo e-mail conta como externo.
    """
    def clean(part: str) -> str:
        return normalize(own_contacts(part, tenant_id))

    # Também sem os comentários: um deles pode partir ao meio uma frase que o modelo leria inteira.
    # E com espaço no lugar da marcação que cola duas palavras: "**CPF**e**senha**".
    changes = str, lambda part: COMMENT.sub("", part), lambda part: re.sub(r"(?<=\w)[*_]{2}(?=\w)", " ", part)
    for change in {change(text): change for change in reversed(changes)}.values():  # sem repetir uma versão igual
        version = clean(change(text))
        flat = " ".join(version.split())
        if any(pattern.search(flat) for pattern in INSTRUCTIONS):
            return INSTRUCTION
        title, _, content = change(text).partition("\n\n")
        if any(section_risk([clean(change(heading)) for heading in headings], clean(change(body)), border)
               for headings, body, border in together or neighborhoods(title, content)):
            return CREDENTIAL
        if any(judge(statement) for statement in statements(version)):
            return CREDENTIAL
    return None
