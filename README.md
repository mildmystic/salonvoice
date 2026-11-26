# SalonVoice

## Run
    cp .env.example .env        # Windows PowerShell: copy .env.example .env
    docker compose up --build

Check http://localhost:8000/health and http://localhost:8001/health

## Phase 0 status
- [x] Folders (/voice, /api, /web, /infra)
- [x] Docker Compose: Postgres, Redis, API, voice worker
- [x] .env.example and .gitignore
- [x] /health endpoints with tests
- [ ] Linting: ruff configured; eslint and pre-commit hooks still to do (yours)
- [ ] CI with GitHub Actions (yours)
- [ ] Next.js app in /web (yours)
