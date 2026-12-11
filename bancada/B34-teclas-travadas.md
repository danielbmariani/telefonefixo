# B34. Teclas que a criança aperta sem querer: travas por tecla e toque fixo

11/12/2026. Continuação do B33 (DND pela tecla Mute). Pedido do Daniel: deixar ligados só os números, o viva-voz e
o volume. Decisões dele: as setas ficam (páginas das teclas de amigos); chamada em espera sai (quem liga ouve
ocupado).

## O que entra (grandstream_xml.TRAVAS_TECLAS_GRP, dentro de pvalues_travas; GRP e GRP-W)

| P-value | Valor | O que faz |
|---|---|---|
| P22441 | 1 | tecla Mute não funciona durante a ligação |
| P1312 | 2 | tecla Headset desligada |
| P22600 | 1 | tecla Mensagem desligada |
| P1341, P1311 | 1 | transferência e conferência desligadas |
| P91 | 1 | sem chamada em espera |
| P8352, P8392 | 4, 1 | toque fixo no 4 (de 0 a 8); a tecla de volume não muda o toque. Volume da ligação livre |
| P2939, P8348 | 1, vazio | nenhuma softkey em repouso |
| P2923, P2925 a P2935 | 1, listas | na ligação: só encerrar, atender, apagar dígito e discar. Sem Hold |

`pvalues_fabrica` devolve tudo ao padrão do template `grp260x_config_1.0.7.74.txt`.
Fica de fora, para teste separado: a trava de teclado com senha (P1382, P8383, P22462, P22463), única forma de
desligar a tecla Send.

## Prova

| Hora | Passo | Resultado |
|---|---|---|
| 13:36 | XML ponteiro com as travas novas só para o teste3 (o GRP2602W da bancada, firmware 1.0.7.48), pelo GDMS, sem trocar o código do servidor | retCode 0 |
| 13:36 | `pjsip show contacts` | teste3 segue registrado, sem reboot |
| 13:36 | `channel originate PJSIP/<ID do teste3> application Wait 2` com history | `180 Ringing` |

| 13:47 | Daniel, com o teste3 em casa | "está ótimo, está tudo funcionando" |
| 13:55 | `deploy/codigo.sh` (só `grandstream_xml.py` diferia do servidor) | portal HTTP 200 |
| 13:56 | `flask gdms-reenviar-config` para os cinco GRPs em uso | retCode 0 nos cinco; os três que estavam ligados seguem registrados, sem reboot; os outros dois estão desligados e recebem ao voltar |

## Em aberto

- Depois do envio e da chamada de teste das 13:36 (não atendida), o visor do teste3 ficou aceso por uns 15 minutos
  e apagou sozinho antes da busca diária das 14:12. Os parâmetros da luz não estavam no envio. Não foi separado se
  a causa é o envio pelo GDMS ou a chamada perdida sem softkey para dispensar o aviso. Para separar: repetir só a
  chamada de 2 s no teste3 e ver quanto tempo o visor fica aceso.
- O teste3 é 2602W no firmware 1.0.7.48; os das famílias são 2601 no 1.0.7.11. Conferir um 2601 na mão.
- Trava de teclado com senha (tecla Send): teste separado.
