# Deploying to production

Deploys backend + frontend to nivora.lk in one command.

## Before you deploy

Commit your changes first. The deploy stops if backend or frontend changes are uncommitted.

## Commands

Open PowerShell in `D:\nivora\system` and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1
```

From any folder:

```powershell
powershell -ExecutionPolicy Bypass -File D:\nivora\system\deploy.ps1
```

Skip the backend tests (saves about 5 minutes):

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -SkipTests
```

Backend only (no frontend build/upload):

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -BackendOnly
```

## What it does

1. Checks the SSH login and that backend/frontend changes are committed.
2. Runs the backend tests.
3. Builds the frontend and zips it.
4. Pushes `main` to GitHub.
5. Copies the zip to the server.
6. On the server: pulls the code, installs packages, migrates, collects static
   files, installs the frontend and restarts the app.
7. Checks that https://api.nivora.lk and https://system.nivora.lk answer.

It ends with **Deploy finished OK.** in green. Anything in red means it stopped at that step.

## Connection details

- SSH: `nivoralk@nivora.lk`, port **1243**
- Key: `C:\Users\pasin\.ssh\nivora_deploy` (authorized in cPanel → Security → SSH Access)

Test the login:

```powershell
ssh -i $HOME\.ssh\nivora_deploy -p 1243 nivoralk@nivora.lk
```

## Manual deploy on the server

In cPanel → Terminal, type:

```bash
deploy
```

This runs the server half only (pull, packages, migrate, static, restart). It does not build the frontend.

Full runbook: `docs/deploy-cpanel.md`.
