FROM ubuntu:24.04
RUN apt-get update \
 && apt-get install -y --no-install-recommends ansible-core openssh-client curl \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 1001 ansible \
 && install -d -o ansible -g ansible -m 700 /keys \
 && install -d -o ansible -g ansible -m 755 /public
COPY ansible /ansible
COPY runner /runner
ENV ANSIBLE_CONFIG=/ansible/ansible.cfg PYTHONUNBUFFERED=1
WORKDIR /ansible
USER ansible
CMD ["sh", "/runner/start.sh"]
