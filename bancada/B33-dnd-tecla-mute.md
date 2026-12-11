# B33. "Não perturbe" ligado pela tecla Mute: diagnóstico e trava pelo GDMS

25/11/2026. Relato de um pai (família da criança A): a amiga (criança B) "só conseguiu ligar nos primeiros dias;
depois toca duas vezes e cai numa mensagem". E o irmão menor "andou apertando um monte de coisa" no aparelho.
Nomes, apelidos e IDs das crianças ficam fora deste registro de propósito.

## O que a central mostrava

- `call_logs`: toda ligação da criança B para a criança A desde 23/11 em `NOANSWER`; no CDR o Dial morre em 1 a 4 s, `billsec` 0.
  O mesmo padrão em 12/11 (14 falhas de 1 s), que passou sozinho.
- Ligação de teste de 2 s da central (`channel originate PJSIP/<ID da criança A> application Wait 1`) com `pjsip set history on`:

```
SIP/2.0 480 Temporarily not available
User-Agent: Grandstream GRP2601 1.0.7.11
Warning: 399 GS "Do-not-disturb is on"
```

  O aparelho não tocou. Asterisk traduz 480 em `DIALSTATUS=NOANSWER`; o `[pos-dial]` toca a frase de sem resposta;
  o `r` do Dial explica os "dois toques" que a criança ouve antes.

## Causa

No GRP260x a tecla Mute com o telefone em repouso liga o DND (`P1565 = 0`, padrão de fábrica, referência
`grp260x_config_1.0.7.74.txt`). Nosso XML não travava isso.

## Trava (grandstream_xml.pvalues_travas, GRP e GRP-W)

| P-value | Valor | O que faz |
|---|---|---|
| P1565 | 2 | Mute Key Functions While Idle: nada |
| P8446 | 0 | Enable DND Feature: recurso desligado (horário e bloqueio são do portal) |

`pvalues_fabrica` devolve os dois ao padrão (0 e 1) quando a família remove o aparelho.

## Prova

| Hora | Passo | Resultado |
|---|---|---|
| 13:43 | `flask gdms-reenviar-config <id>` (teste3, o GRP2602W da bancada) + `gdms-fila` | retCode 0; aparelho seguiu registrado, sem reboot, sem rebuscar o P237 |
| 13:45 | mesmo para o aparelho da criança A | retCode 0 |
| 13:46 | teste de 2 s para a criança A com history | `180 Ringing` (antes: `480`). O DND caiu só com o envio; ninguém tocou no aparelho |
| 13:47 | envio para os outros quatro GRPs | retCode 0 nos quatro; um deles está desligado desde 20/11 e recebe quando voltar |

Aparelhos novos já nascem com a trava (o XML ponteiro do GDMS e o do nosso servidor usam `pvalues_travas`).
