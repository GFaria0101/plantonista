FROM ubuntu:24.04
RUN apt-get update \
 && apt-get install -y --no-install-recommends openssh-server sudo python3 iproute2 procps \
 && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* \
 && mkdir -p /run/sshd \
 && useradd --create-home --uid 1001 --shell /bin/bash ansible \
 && echo 'ansible ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/ansible
COPY host/sshd.conf /etc/ssh/sshd_config.d/lab.conf
COPY host/start.sh /start.sh
CMD ["sh", "/start.sh"]
