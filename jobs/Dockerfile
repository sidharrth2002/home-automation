# The sandbox a background job runs in (core/jobs.py): plain Python with the usual scraping and data libraries, run as
# an unprivileged user in a throwaway container that only sees the job's own folder. A job can add packages
# (input.packages), installed into the container for that run only.
FROM python:3.13.17-slim-trixie
RUN pip install --no-cache-dir requests==2.32.3 httpx==0.28.1 beautifulsoup4==4.12.3 lxml==5.3.0 pandas==2.2.3 \
 && useradd --create-home --uid 1000 job
USER job
WORKDIR /work
ENV PIP_USER=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONUNBUFFERED=1 PATH=/home/job/.local/bin:$PATH
