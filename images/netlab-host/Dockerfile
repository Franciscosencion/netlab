# netlab-host: a small Linux host for labs (~20 MB). Alpine with the tools the lab guides use:
# iproute2 (bonds, routes), ping, tcpdump, iperf (2.x: multicast send and join), iperf3, curl,
# and an SSH server with the lab login admin/admin.
FROM alpine:3.20
RUN apk add --no-cache bash iproute2 iputils tcpdump iperf iperf3 curl openssh-server \
 && adduser -D -s /bin/bash admin \
 && echo "admin:admin" | chpasswd \
 && sed -i 's/^#\?PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config \
 && ssh-keygen -A
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh
CMD ["/entrypoint.sh"]
