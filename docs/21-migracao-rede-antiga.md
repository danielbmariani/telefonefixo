# 21. Rede antiga dentro da nova: os aparelhos de 2026 sem ninguém tocar neles

Escrito em 17/11/2026. Pergunta do Daniel: dá para integrar os telefones de telefone-fixo.duckdns.org ao
telefonefixo.org sem acesso aos aparelhos e sem incomodar as famílias, mantendo números e permissões?

## 0. Resposta curta

- Dá. Os aparelhos continuam como estão; as famílias continuam ligando; os números de 3 dígitos
  (nove ramais `0XX`) ficam como os únicos IDs curtos da rede; amizades, horários, contas e senhas de
  site entram por um comando.
- O porém que define o desenho: os aparelhos têm gravado o **IP numérico** do VPS antigo, sem nome e
  sem servidor de provisionamento, e esse IP é **efêmero** na Oracle (conferido pela CLI em 17/11): não
  se move para outra máquina. Então o VPS antigo fica ligado só como **encaminhador** da porta SIP para
  a central nova. Reversível em segundos.
- Decisões do Daniel em 17/11/2026: VPS antigo não morre; aparelhos antigos ficam em TCP sem cifra;
  celular dos pais por Groundwire e grupo pelo `0` + ramal morrem (ninguém usa); os pais aceitam os
  termos novos no primeiro login e recebem um aviso com o site novo.

## 1. O que existe na rede antiga (lido em 17/11/2026)

| Quantos | Aparelho (User-Agent no Asterisk) | Registrado |
|---|---|---|
| 4 ramais | Grandstream HT802V2 (fw 1.0.1.13 a 1.0.5.4) | sim, TCP |
| 3 ramais | Grandstream GXP1610 1.0.7.64 | sim (um por UDP, configurado pela família; os outros TCP) |
| 2 ramais | HT802V2 | não (desligados) |
| 1 ramal | nunca ativado | não |
| 1 ramal 9XXX | Groundwire (Acrobits SIPIS), do Daniel | sim |

Banco: 10 contas, 9 aparelhos ativados, 68 permissões (33 pares recíprocos; 4 autorizações de
um lado só), 14 horários, 223 ligações nos 30 dias anteriores. Chamada em grupo: 30 no total, a última em
junho. Celular dos pais: só o do Daniel (44 ligações, todas do filho dele). Hash de senha do site: o mesmo PBKDF2
`salt:hash` deste portal.

O que o script antigo gravou nos aparelhos (`configurar-telefone.sh`): P47 = IP numérico, P35/P36 =
ramal, P34 = senha SIP, P130 = TCP, P32 = registro a cada 2 min. Nada de P237: o servidor de
configuração ficou no padrão de fábrica (`fm.grandstream.com/gs`). No HT80x V2 o "Automatic Upgrade" de
fábrica é "No" (P22296=0): o adaptador só fala com a Grandstream no boot.

## 2. Desenho

```
[HT802V2 / GXP1610] --SIP 5060--> [VPS antigo, IP fixo gravado]  --DNAT 5060-->  [central telefonefixo.org]
         \______________________________ RTP (voz) direto ________________________________/
```

1. **Central nova.** Ramais `0XX` em `ps_endpoints`/`ps_auths`/`ps_aors` com a senha SIP que está
   gravada no aparelho (lida do `pjsip_wizard.conf` antigo), sem transporte fixo e sem cifra
   (`criancas.CIFRAGENS['legado']`). TCP e UDP 5060 reabertos **só para o IP do VPS antigo** (iptables
   e NSG; a B26 tinha fechado a 5060 para todos).
2. **Portal.** ID legado = 3 dígitos começando com 0 (`ids.ID_LEGADO_RE`); nunca é sorteado. Vale em
   amizade (a família nova digita o ramal de 3 dígitos), discagem (`_0XX` no dialplan, mesma sub-rotina
   `[chamada-crianca]`), celular da família (`9` ou `8` + ID legado), cartão, histórico. O telefone entra com
   `modelo = 'legado'`: sem MAC, sem GDMS, sem XML, sem reconfigurar, sem cifragem; a página
   "Telefone" é própria (`telefone_legado.html`) e só oferece "Remover telefone", que abre o cadastro
   de um GRP no lugar.
3. **Importação** (`flask importar-legado telefone.db pjsip_wizard.conf [--simular]`,
   `servicos/legado.py`): contas (e-mail existente é reaproveitado), crianças (nome vira apelido
   normalizado e nome falado), ramais, telefones legados em `registrado`, amizades (duas direções =
   aceita; uma = pendente sem e-mail), horários, ligações dos últimos 90 dias. Roda quantas vezes for
   preciso; o que existe é pulado.
4. **VPS antigo** (`deploy/rede-antiga.sh virar`): Asterisk e portal antigos param; `ip_forward`,
   DNAT + MASQUERADE de 5060 TCP/UDP para a central, FORWARD liberado; site antigo redireciona para
   telefonefixo.org. Os aparelhos re-registram em até 2 min. A voz não passa pelo VPS antigo: o SDP da
   central aponta para o IP dela, e `rtp_symmetric` devolve para onde o áudio veio.
5. **Prova por aparelho.** O telefone legado nasce em `registrado`; o observador SIP só o promove a
   `ativo` na primeira ligação feita nesta central. É a prova da virada, aparelho por aparelho.

## 3. O que não entra, e por quê

- **Celular dos pais por Groundwire** (ramais 9XXX). Só o Daniel usou. Aqui o celular é número real pelo
  tronco; ele cadastra o dele no site.
- **Grupo pelo `0` + ramal.** Última chamada em junho; o doc 16 já tinha descartado a mecânica. Os
  grupos novos (família monta no site, criança disca `0` + 1 dígito) ficam disponíveis para eles.
- **Consentimentos.** As contas migradas nunca aceitaram os termos daqui: o site pede no primeiro
  login (`consentimento_obrigatorio`). Quem nunca entrar continua ligando.
- **TLS e SRTP** para os 7 aparelhos: ficam em TCP puro, como hoje. A reconciliação diária e o
  `sip-cifragem todas` pulam as linhas legadas.
- **Os aparelhos** (MAC, serial, senha admin): a central não sabe nada deles além do User-Agent que
  aparece no registro. Para trocar por GRP, a família remove o legado e cadastra o novo.

## 4. Roteiro da virada

1. `deploy/codigo.sh` (portal com o legado) e `deploy/grupos.sh` ou cópia do `extensions.conf` novo
   (`[chamada-crianca]`, `_0XX`, `_[89]0XX`) + `dialplan reload`.
2. `deploy/rede-antiga.sh importar` (simulação): conferir o relatório. Depois `--gravar`.
3. `deploy/rede-antiga.sh abrir`: 5060 só do IP antigo; testa do VPS antigo.
4. **Prova com o HT802 do Daniel** antes dos outros: no VPS antigo, uma regra DNAT só para o IP
   da casa dele (`-s <ip da casa>`), ligação real HT802 ↔ GRP de bancada nos dois sentidos, conferida em
   `call_logs` e no estado do telefone (`registrado` → `ativo`). Sem isso, não vira.
5. `deploy/rede-antiga.sh virar`, de noite. `estado` em 2 min mostra os 7 na central nova.
6. Aviso do Daniel aos pais: migrou, site novo é telefonefixo.org, tudo o mais igual.
7. Se algo der errado: `deploy/rede-antiga.sh voltar` (religa o Asterisk antigo; aparelhos voltam em 2 min).

## 5. Depois, sem incomodar: se livrar do VPS antigo

Os 4 HT802V2 falam com a nuvem da Grandstream no boot (bancada B05: o do Daniel apareceu no GDMS com
firmware e IP da casa). Com MAC e número de série de cada um (etiqueta, caixa, nota), dá para cadastrá-los
no GDMS e empurrar a configuração nova (telefonefixo.org por TLS, P237 nosso); aplica no próximo boot do
adaptador, ou forçado com SIP NOTIFY `check-sync` a partir da central antiga. Provar primeiro com o do Daniel.
Os 3 GXP1610 não entram no GDMS (B06: 30012/30068) e só mudam com alguém abrindo a interface web na
casa: 3 famílias, quando houver contato por outro motivo. Quando não sobrar aparelho apontando para o
IP antigo, o VPS antigo pode morrer.

Risco a lembrar: um encaminhador é ainda mais ocioso que o Asterisk antigo; a Oracle recicla instância
always-free parada (o VPS antigo está há 222 dias no ar com carga zero e não foi reciclado, mas não é
garantia).

## 6. Como foi (17/11/2026)

- 11h: portal (`deploy/codigo.sh`) e dialplan novos na central; `dialplan reload` sem derrubar ninguém.
- 11h30: `rede-antiga.sh importar` simulado e gravado: 8 contas criadas, 1 reaproveitada (a do Daniel), 9
  crianças, 32 amizades aceitas, 4 pendentes, 14 horários, 542 ligações. O apelido do filho do Daniel saiu com o
  ramal no fim, porque o apelido já era o do GRP dele. A geração dos apelidos falados (piper) levou uns 3 minutos.
- 11h35: `abrir` (iptables + NSG só para o IP antigo) e `virar --so <ip da casa do Daniel>`. O HT802 do Daniel **não** veio:
  ele mantém uma conexão TCP aberta com o Asterisk antigo, e o DNAT só pega conexão nova. `ss -K` no VPS
  antigo derrubou a conexão; o aparelho registrou na central nova em 50 s, com o IP do VPS antigo como
  origem (mascarado). Prova: 100#, HT → GRP (9 s, ALLOWED), GRP → HT tocou; o telefone virou `ativo`.
- 14h50, crianças na escola: `virar` geral. Asterisk e portal antigos parados, site antigo redirecionando.
  6 de 7 aparelhos registraram em 50 s. O sétimo, o GXP1610 configurado pela família (UDP, registro de
  fábrica de 1 hora), não enviava nada na hora e entrou sozinho 30 minutos depois. Os 2 desligados seguem como antes.
- Dois ajustes no script depois da virada: apagar no conntrack os fluxos UDP 5060 que já existiam (um fluxo
  antigo mantido pelo keep-alive não passa pelo DNAT), e um limite de 30 pacotes por minuto por origem no
  FORWARD, porque os scanners de SIP que batiam no Asterisk antigo passaram a ser repassados à central
  mascarados como o IP antigo (a central já recebia scanners direto na UDP 5060 dos troncos; não é exposição
  nova, só não queremos que o encaminhador amplifique).
- Cópia do banco e do `pjsip_wizard.conf` antigos em `/var/lib/rede-aberta/rede-antiga/` na central (só root).

## 7. Risco aceito: varredura dos IDs curtos (17/11/2026)

Com 9 IDs de 3 dígitos, digitar 000 a 099 acerta 9 em 100 e revela o apelido na confirmação do pedido.
O que segura: conta verificada para pedir, 10 pendentes por criança e 20 por dia por conta (alerta
`suspeita_pedidos_massa`), aceite da outra família, bloqueio silencioso após duas recusas, e no telefone
só amizade aceita toca. Decisão do Daniel: esperar; se aparecer abuso, a regra é pedido para ID legado só
partir da própria família legada (uma condição em `amizades.pedir`, turmas continuam). Solução definitiva:
renumerar para 6 dígitos quando os aparelhos forem reconfigurados pelo GDMS.

## 8. Incidente: fail2ban baniu o encaminhador (27 e 28/11/2026)

Sintoma relatado em 28/11 à tarde: de um aparelho antigo, qualquer número discado dava ocupado. Na central ele
estava `Unavailable`, e `rede-antiga.sh estado` não mostrava nenhum `0XX`. O VPS antigo encaminhava normalmente
(SYN e REGISTER saíam dele para a central), mas a central respondia ICMP *port unreachable* para tudo que vinha
do IP antigo: regra `reject` do fail2ban (jail `asterisk`), avaliada antes do `ACCEPT` da porta 5060 para esse IP.

Causa: a amplificação prevista no item 6. Os scanners de SIP que batem no VPS antigo chegam à central mascarados
com o IP dele; cinco `InvalidAccountID` (contas que não existem) em 10 minutos bastaram para o ban de 24 h. O
limite de 30 pacotes/min por origem no FORWARD do VPS antigo reduz o volume, mas não o número de contas inválidas.
Linha do tempo no `fail2ban.log`: ban em 17/11 14:48 (desfeito na hora da virada), ban em 27/11 06:24, unban
automático em 28/11 06:24 e novo ban dois minutos depois. A rede antiga ficou fora do ar por cerca de 32 h sem
ninguém reclamar antes da tarde de 28/11.

Correção: `ignoreip = 127.0.0.1/8 ::1 163.176.157.229` na jail `asterisk`
(`deploy/seguranca/fail2ban-jail.local`), `fail2ban-client reload asterisk` e `unbanip`. Os 7 aparelhos
registraram em 30 s. Os scanners que passam pelo encaminhador seguem rejeitados pelo Asterisk (senha errada ou
conta inexistente), só não geram mais ban; esse é o preço de não distinguir a origem atrás do MASQUERADE.
Pendência: um alerta no job diário quando nenhum `0XX` estiver registrado, para não depender de alguém ligar.
