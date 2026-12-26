# O sistema do Pi sem o hardware: Debian 13, com o Python dele, o mosquitto do
# apt e só os pacotes que a documentação e o install.sh mandam instalar.
#
# O python3-lgpio só existe no repositório da Raspberry Pi, e só para ARM. Aqui
# ele é compilado à parte e posto no Python do SISTEMA, que é onde o apt o põe.
FROM debian:trixie-slim AS lgpio
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3-dev python3-pip gcc swig make libc6-dev
# PYPI=1: embute o código C em vez de procurar a liblgpio no sistema.
RUN PYPI=1 pip wheel -q --no-deps -w /rodas lgpio==0.2.2.0

FROM debian:trixie-slim AS pi
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-venv python3-pip python3-gpiozero \
      mosquitto mosquitto-clients procps ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home setrem
COPY --from=lgpio /rodas /opt/rodas
RUN pip install -q --no-deps --target /usr/lib/python3/dist-packages /opt/rodas/*.whl
CMD ["sleep", "infinity"]

# A suíte do RobotEye usa git e node; o robô não tem node, então fica à parte.
FROM pi AS suites
RUN apt-get update \
 && apt-get install -y --no-install-recommends git nodejs \
 && rm -rf /var/lib/apt/lists/*
# Só adianta o download: a rodada instala o pyproject.toml do RobotEye por cima,
# e o pip baixa o que faltar ou não servir.
RUN python3 -m venv /v \
 && /v/bin/pip install -q --no-cache-dir --no-compile hatchling pygame httpx python-dotenv numpy \
      paho-mqtt pytest pytest-cov ruff mypy
