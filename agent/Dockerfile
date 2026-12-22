FROM node:24-bookworm-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl git jq openssh-client python3 \
    && rm -rf /var/lib/apt/lists/*
ARG UV_VERSION=0.12.5
RUN curl -LsSf "https://astral.sh/uv/${UV_VERSION}/install.sh" \
    | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh

ARG CLAUDE_CODE_VERSION=2.1.353
RUN npm install -g @anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}

ARG TESTBED_SKILLS_COMMIT=9982f5d72e086e26365d7dfed30085ba4eade49a
RUN git clone -q https://github.com/cloud-conversations/testbed-skills.git /opt/testbed-skills \
    && git -C /opt/testbed-skills checkout -q ${TESTBED_SKILLS_COMMIT} \
    && mkdir -p /opt/claude/plain /opt/claude/testbed-skills/skills \
    && cp -R /opt/testbed-skills/plugins/chameleon/skills/. \
        /opt/testbed-skills/plugins/experiment-validator/skills/. \
        /opt/claude/testbed-skills/skills/

ARG UID=1000
RUN userdel -r node && useradd -m -u ${UID} -s /bin/bash agent \
    && mkdir -p /home/agent/.config /home/agent/.claude && chown -R agent /home/agent
LABEL cc-bench.claude-code="${CLAUDE_CODE_VERSION}" cc-bench.testbed-skills="${TESTBED_SKILLS_COMMIT}"
COPY entrypoint.sh /usr/local/bin/entrypoint.sh
USER agent
ENV HOME=/home/agent
ENTRYPOINT ["entrypoint.sh"]
