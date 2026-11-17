#!/usr/bin/env bash
# rede-antiga.sh — liga a rede antiga (telefone-fixo.duckdns.org) a esta central sem tocar nos aparelhos (doc 21).
#
# Os aparelhos antigos (HT802V2 e GXP1610) tem gravado o IP numerico do VPS antigo, que e efemero na Oracle e nao
# se move. Entao o VPS antigo vira so um encaminhador: a porta SIP 5060 (TCP e UDP) e redirecionada para esta
# central, o Asterisk e o portal antigos param, e o site antigo redireciona para telefonefixo.org. Os aparelhos
# re-registram sozinhos em ate 2 minutos (expiracao de 120 s). A voz (RTP) vai direto do aparelho a esta central.
#
# Rodar da maquina do operador, nesta ordem, conferindo cada passo:
#   deploy/rede-antiga.sh importar            copia telefone.db e pjsip_wizard.conf do VPS antigo para a central e roda
#                                             `flask importar-legado --simular` (nada gravado): confira o relatorio
#   deploy/rede-antiga.sh importar --gravar   idem, gravando (contas, criancas 0XX, ramais, amizades, horarios, ligacoes)
#   deploy/rede-antiga.sh abrir               central nova: aceita TCP e UDP 5060 vindos SO do IP antigo (iptables + NSG)
#                                             e testa, do VPS antigo, se a porta responde
#   deploy/rede-antiga.sh virar --so <ip>     prova (B32): encaminha so o que vem desse IP (a casa de um aparelho de teste); o Asterisk
#                                             antigo continua com os outros. `voltar --so <ip>` desfaz so isso.
#   deploy/rede-antiga.sh virar               VPS antigo: para Asterisk e portal antigos, liga o encaminhamento e o
#                                             redirecionamento do site. Reversivel com `voltar`.
#   deploy/rede-antiga.sh voltar              desfaz `virar`: tira o encaminhamento (parcial tambem), religa Asterisk e portal
#   deploy/rede-antiga.sh estado              quem esta registrado em cada central (aparelhos antigos aparecem na nova
#                                             com o IP do VPS antigo, porque o encaminhador mascara a origem)
#
# Le ~/.config/rede-aberta/bancada.env (BANCADA_IP, BANCADA_SSH_KEY) e ~/.config/rede-aberta/rede-antiga.env:
#   ANTIGA_IP=<ip do VPS antigo>
#   ANTIGA_SSH_KEY=~/.../telefone_fixo/ssh-key-2026-03-02.key
# Nunca imprime senhas. O telefone.db e o pjsip_wizard.conf copiados ficam em /var/lib/rede-aberta/rede-antiga/ na
# central (so root), como copia de seguranca da rede antiga.
set -euo pipefail
ACAO="${1:-}"; shift || true
GRAVAR=0; [ "${1:-}" = "--gravar" ] && GRAVAR=1
SO=""; [ "${1:-}" = "--so" ] && SO="${2:?--so precisa do IP}"
ENVF="$HOME/.config/rede-aberta/bancada.env"; ENVA="$HOME/.config/rede-aberta/rede-antiga.env"
set -a; . "$ENVF"; . "$ENVA"; set +a
: "${BANCADA_IP:?}" "${BANCADA_SSH_KEY:?}" "${ANTIGA_IP:?}" "${ANTIGA_SSH_KEY:?}"
KN="${BANCADA_SSH_KEY/#\~/$HOME}"; KA="${ANTIGA_SSH_KEY/#\~/$HOME}"
NOVA=(ssh -i "$KN" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 "ubuntu@$BANCADA_IP")
ANTIGA=(ssh -i "$KA" -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 "ubuntu@$ANTIGA_IP")
DIR=/var/lib/rede-aberta/rede-antiga

case "$ACAO" in
importar)
  echo "==> 1. copiando banco e senhas SIP do VPS antigo"
  TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
  "${ANTIGA[@]}" "sudo tar -C / -czf - opt/telefone-portal/data/telefone.db etc/asterisk/pjsip_wizard.conf" > "$TMP/antiga.tgz"
  "${NOVA[@]}" "sudo mkdir -p $DIR && sudo chmod 700 $DIR && sudo rm -f /tmp/antiga.tgz"
  scp -i "$KN" -q "$TMP/antiga.tgz" "ubuntu@$BANCADA_IP:/tmp/antiga.tgz"
  echo "==> 2. importando na central ($([ $GRAVAR = 1 ] && echo GRAVANDO || echo simulacao))"
  "${NOVA[@]}" "sudo bash -s" <<REMOTO
set -euo pipefail
tar -C $DIR -xzf /tmp/antiga.tgz --strip-components=3 opt/telefone-portal/data/telefone.db
tar -C $DIR -xzf /tmp/antiga.tgz --strip-components=2 etc/asterisk/pjsip_wizard.conf
rm -f /tmp/antiga.tgz; chmod 600 $DIR/*
# o comando roda como o usuario do portal (grava apelidos falados em VOZ_DIR); ele le copias temporarias
cp $DIR/telefone.db /tmp/rede-antiga.db; cp $DIR/pjsip_wizard.conf /tmp/rede-antiga.wizard; chown rede:rede /tmp/rede-antiga.*; chmod 600 /tmp/rede-antiga.*
cd /opt/rede-aberta/portal
sudo -u rede bash -c "set -a; . /etc/rede-aberta/portal.env; set +a; FLASK_APP=wsgi:app /opt/rede-aberta/venv/bin/flask importar-legado /tmp/rede-antiga.db /tmp/rede-antiga.wizard $([ $GRAVAR = 1 ] || echo --simular)"
rm -f /tmp/rede-antiga.*
REMOTO
  ;;

abrir)
  echo "==> 1. iptables da central: TCP e UDP 5060 so do IP antigo"
  "${NOVA[@]}" "sudo bash -s" <<REMOTO
set -euo pipefail
for p in tcp udp; do
  iptables -C INPUT -s $ANTIGA_IP -p \$p --dport 5060 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -s $ANTIGA_IP -p \$p --dport 5060 -j ACCEPT
done
netfilter-persistent save >/dev/null 2>&1 || true
iptables -S INPUT | grep -E -- "--dport 5060 " | sed 's/^/    /'
asterisk -rx "pjsip show transports" | awk '/^ *Transport:/ && !/<Trans/{print "    " \$2, \$3, \$6}'
REMOTO
  echo "==> 2. regra de rede na Oracle (NSG rede-aberta-sip-tls, so do IP antigo)"
  TENANCY=$(awk -F= '/^tenancy/{gsub(/ /,"",$2);print $2;exit}' ~/.oci/config)
  INST=$(oci compute instance list --compartment-id "$TENANCY" --all --query 'data[?"lifecycle-state"==`RUNNING`].id' | python3 -c 'import json,sys; print("\n".join(json.load(sys.stdin)))')
  VNIC=""
  for i in $INST; do
    v=$(oci compute instance list-vnics --instance-id "$i" --query "data[?\"public-ip\"=='$BANCADA_IP'].id | [0]" --raw-output 2>/dev/null || true)
    [ -n "$v" ] && [ "$v" != "None" ] && VNIC="$v"
  done
  test -n "$VNIC" || { echo "nao achei a VNIC da central na Oracle"; exit 1; }
  VCN=$(oci network vnic get --vnic-id "$VNIC" --query 'data."subnet-id"' --raw-output | xargs -I{} oci network subnet get --subnet-id {} --query 'data."vcn-id"' --raw-output)
  NSG=$(oci network nsg list --compartment-id "$TENANCY" --vcn-id "$VCN" --display-name rede-aberta-sip-tls --query 'data[0].id' --raw-output 2>/dev/null || true)
  if [ -z "$NSG" ] || [ "$NSG" = "None" ]; then
    echo "    NSG rede-aberta-sip-tls nao existe (deploy/tls.sh cria): abra TCP e UDP 5060 para $ANTIGA_IP/32 no console"; exit 1
  fi
  JA=$(oci network nsg rules list --nsg-id "$NSG" --all --query "length(data[?source=='$ANTIGA_IP/32'])" --raw-output 2>/dev/null || echo 0)
  if [ "$JA" = "0" ]; then
    oci network nsg rules add --nsg-id "$NSG" --security-rules "[
      {\"direction\":\"INGRESS\",\"protocol\":\"6\",\"source\":\"$ANTIGA_IP/32\",\"sourceType\":\"CIDR_BLOCK\",\"isStateless\":false,\"description\":\"SIP TCP da rede antiga (encaminhador)\",\"tcpOptions\":{\"destinationPortRange\":{\"min\":5060,\"max\":5060}}},
      {\"direction\":\"INGRESS\",\"protocol\":\"17\",\"source\":\"$ANTIGA_IP/32\",\"sourceType\":\"CIDR_BLOCK\",\"isStateless\":false,\"description\":\"SIP UDP da rede antiga (encaminhador)\",\"udpOptions\":{\"destinationPortRange\":{\"min\":5060,\"max\":5060}}}]" >/dev/null
    echo "    regras criadas"
  else
    echo "    regras ja existiam"
  fi
  echo "==> 3. do VPS antigo, a porta da central responde?"
  "${ANTIGA[@]}" "timeout 6 bash -c 'exec 3<>/dev/tcp/$BANCADA_IP/5060' && echo '    TCP 5060 da central responde ao VPS antigo' || { echo '    NAO responde: confira security list/NSG'; exit 2; }"
  ;;

virar)
  if [ -n "$SO" ]; then
    echo "==> VPS antigo: encaminhar 5060 para $BANCADA_IP SO do IP $SO (prova); o resto segue no Asterisk antigo"
    "${ANTIGA[@]}" "sudo bash -s" <<REMOTO
set -euo pipefail
NOVA=$BANCADA_IP
sysctl -q -w net.ipv4.ip_forward=1
add() { iptables -t "\$1" -C "\$2" "\${@:4}" 2>/dev/null || iptables -t "\$1" -I "\${@:2}"; }   # \$3 = posicao, que o -C nao aceita
for p in tcp udp; do
  add nat PREROUTING 1 -s $SO -p \$p --dport 5060 -j DNAT --to-destination \$NOVA:5060
  add nat POSTROUTING 1 -d \$NOVA -p \$p --dport 5060 -j MASQUERADE
  add filter FORWARD 1 -d \$NOVA -p \$p --dport 5060 -j ACCEPT
done
add filter FORWARD 1 -m state --state RELATED,ESTABLISHED -j ACCEPT
# o aparelho mantem uma conexao TCP aberta com o Asterisk antigo; o DNAT so pega conexao nova: derruba a atual.
# Por UDP (GXP1610 por UDP) o fluxo ja esta na tabela de conexoes e o keep-alive o mantem vivo: apaga a entrada.
ss -K dst $SO sport = :5060 >/dev/null 2>&1 || true
command -v conntrack >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q conntrack >/dev/null 2>&1 || true
conntrack -D -s $SO -p udp --dport 5060 >/dev/null 2>&1 || true
echo "--- nat:"; iptables -t nat -S PREROUTING | grep 5060 | sed 's/^/    /'
REMOTO
    echo "==> feito. O aparelho desse IP re-registra na central nova em ate 2 min (nao persistido: some num reboot do VPS antigo)"
    exit 0
  fi
  echo "==> VPS antigo: parar Asterisk e portal, encaminhar 5060 para $BANCADA_IP, redirecionar o site"
  "${ANTIGA[@]}" "sudo bash -s" <<REMOTO
set -euo pipefail
NOVA=$BANCADA_IP
systemctl stop asterisk telefone-portal
systemctl disable asterisk telefone-portal >/dev/null 2>&1
sysctl -q -w net.ipv4.ip_forward=1; echo 'net.ipv4.ip_forward=1' > /etc/sysctl.d/99-rede-antiga.conf
add() { iptables -t "\$1" -C "\$2" "\${@:4}" 2>/dev/null || iptables -t "\$1" -I "\${@:2}"; }   # \$3 = posicao, que o -C nao aceita
for p in tcp udp; do
  add nat PREROUTING 1 -p \$p --dport 5060 -j DNAT --to-destination \$NOVA:5060
  add nat POSTROUTING 1 -d \$NOVA -p \$p --dport 5060 -j MASQUERADE
  add filter FORWARD 1 -d \$NOVA -p \$p --dport 5060 -j ACCEPT
done
add filter FORWARD 1 -m state --state RELATED,ESTABLISHED -j ACCEPT
# scanners de SIP batiam no Asterisk antigo e agora seriam repassados a central mascarados como o IP antigo:
# mais de 30 pacotes por minuto de uma mesma origem sao descartados (um aparelho faz 1 registro a cada 2 min)
add filter FORWARD 1 -d \$NOVA -p udp --dport 5060 -m hashlimit --hashlimit-above 30/min --hashlimit-burst 30 --hashlimit-mode srcip --hashlimit-name sip-antiga-udp -j DROP
add filter FORWARD 1 -d \$NOVA -p tcp --dport 5060 -m hashlimit --hashlimit-above 30/min --hashlimit-burst 30 --hashlimit-mode srcip --hashlimit-name sip-antiga-tcp -j DROP
netfilter-persistent save >/dev/null 2>&1 || true
# fluxos UDP que ja existiam (GXP1610 por UDP) nao passam pelo DNAT enquanto o keep-alive os mantiver vivos: apaga
command -v conntrack >/dev/null || DEBIAN_FRONTEND=noninteractive apt-get install -y -q conntrack >/dev/null 2>&1 || true
conntrack -D -p udp --dport 5060 >/dev/null 2>&1 || true
# site antigo: so redireciona (o certificado continua renovando pelo certbot)
S=/etc/nginx/sites-available/telefone-portal
[ -f \$S.antes-da-virada ] || cp \$S \$S.antes-da-virada
cat > \$S <<'NGX'
server {
    listen 80;
    server_name telefone-fixo.duckdns.org _;
    return 301 https://telefonefixo.org\$request_uri;
}
server {
    listen 443 ssl;
    server_name telefone-fixo.duckdns.org;
    ssl_certificate /etc/letsencrypt/live/telefone-fixo.duckdns.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/telefone-fixo.duckdns.org/privkey.pem;
    return 301 https://telefonefixo.org\$request_uri;
}
NGX
nginx -t -q && systemctl reload nginx
echo "--- nat:"; iptables -t nat -S PREROUTING | grep 5060 | sed 's/^/    /'
echo "--- asterisk antigo: \$(systemctl is-active asterisk)   portal antigo: \$(systemctl is-active telefone-portal)"
REMOTO
  echo "==> feito. Em ate 2 min os aparelhos aparecem na central nova: deploy/rede-antiga.sh estado"
  ;;

voltar)
  if [ -n "$SO" ]; then
    echo "==> VPS antigo: tirar o encaminhamento parcial do IP $SO"
    "${ANTIGA[@]}" "sudo bash -s" <<REMOTO
set -euo pipefail
NOVA=$BANCADA_IP
for p in tcp udp; do
  while iptables -t nat -C PREROUTING -s $SO -p \$p --dport 5060 -j DNAT --to-destination \$NOVA:5060 2>/dev/null; do
    iptables -t nat -D PREROUTING -s $SO -p \$p --dport 5060 -j DNAT --to-destination \$NOVA:5060; done
done
echo "--- nat:"; iptables -t nat -S PREROUTING | grep 5060 | sed 's/^/    /' || echo "    (vazio)"
REMOTO
    exit 0
  fi
  echo "==> VPS antigo: tirar o encaminhamento e religar Asterisk e portal antigos"
  "${ANTIGA[@]}" "sudo bash -s" <<REMOTO
set -euo pipefail
NOVA=$BANCADA_IP
del() { while iptables -t "\$1" -C "\${@:2}" 2>/dev/null; do iptables -t "\$1" -D "\${@:2}"; done; }
# regras parciais da prova (--so <ip>), se sobraram
iptables -t nat -S PREROUTING | grep -- "--dport 5060 -j DNAT" | sed 's/^-A /-D /' | while read -r r; do iptables -t nat \$r; done
for p in tcp udp; do
  del nat PREROUTING -p \$p --dport 5060 -j DNAT --to-destination \$NOVA:5060
  del nat POSTROUTING -d \$NOVA -p \$p --dport 5060 -j MASQUERADE
  del filter FORWARD -d \$NOVA -p \$p --dport 5060 -j ACCEPT
done
del filter FORWARD -m state --state RELATED,ESTABLISHED -j ACCEPT
del filter FORWARD -d \$NOVA -p udp --dport 5060 -m hashlimit --hashlimit-above 30/min --hashlimit-burst 30 --hashlimit-mode srcip --hashlimit-name sip-antiga-udp -j DROP
del filter FORWARD -d \$NOVA -p tcp --dport 5060 -m hashlimit --hashlimit-above 30/min --hashlimit-burst 30 --hashlimit-mode srcip --hashlimit-name sip-antiga-tcp -j DROP
netfilter-persistent save >/dev/null 2>&1 || true
S=/etc/nginx/sites-available/telefone-portal
[ -f \$S.antes-da-virada ] && cp \$S.antes-da-virada \$S && nginx -t -q && systemctl reload nginx
systemctl enable --now asterisk telefone-portal >/dev/null 2>&1
echo "--- asterisk antigo: \$(systemctl is-active asterisk)   portal antigo: \$(systemctl is-active telefone-portal)"
REMOTO
  ;;

estado)
  echo "==> central nova (ramais 0XX = rede antiga)"
  "${NOVA[@]}" "sudo asterisk -rx 'pjsip show contacts' | grep -E '^ *Contact: *0[0-9]{2}/' | sed 's/^/    /' || echo '    nenhum aparelho antigo registrado'"
  echo "==> VPS antigo"
  "${ANTIGA[@]}" "systemctl is-active asterisk >/dev/null && sudo asterisk -rx 'pjsip show contacts' | grep -E '^ *Contact:' | sed 's/^/    /' || echo '    asterisk antigo parado (encaminhando)'"
  ;;

*)
  sed -n '2,24p' "$0"; exit 1 ;;
esac
echo "==> fim"
