# Fork jpcosec/scion

Este repositorio es el fork de [GoogleCloudPlatform/scion](https://github.com/GoogleCloudPlatform/scion) que usa el workspace SLDB_1. Corre **solo en robocop2** (`/mnt/ssd/proyectos/SLDB_1/scion`); la laptop no tiene checkout, binario ni `~/.scion`.

Lo que sigue es lo propio del fork. Todo lo demás es scion de upstream y se documenta en `docs-site/`.

## Remotos

| Remoto | URL | Uso |
|---|---|---|
| `origin` | `https://github.com/jpcosec/scion.git` | El fork. `main` se empuja aquí. |
| `upstream` | `https://github.com/GoogleCloudPlatform/scion.git` | Solo lectura: de aquí se mergea. |

La cuenta `jpruizAntonIA` es la de AntonIA y no se usa desde SLDB_1: ni remoto, ni push, ni registro de imágenes. Hasta el 2026-12-09 el `origin` apuntaba por error a `jpruizAntonIA/scion`; ese remoto se borró y el fork se recreó en `jpcosec`. Las imágenes siguen en esa cuenta (ver "Pendiente").

## Merge desde upstream

Se mergea, no se rebasea: el fork tiene historia propia (desk, store, harness de pi).

```bash
git fetch upstream
git merge-tree --write-tree --name-only main upstream/main   # vista previa de conflictos
git merge --no-ff upstream/main
```

Después del merge, en robocop2 y con `TMPDIR=/dev/shm` (el disco raíz es un HDD lento):

```bash
export PATH=$HOME/.local/bin:$HOME/.local/go/bin:$PATH
go build -buildvcs=false ./... && go vet ./cmd/...
make test-fast-ci        # usa -tags no_sqlite
```

Un test que falla se compara contra `upstream/main` puro en un worktree temporal, en la misma máquina: si falla igual, es del entorno, no del merge.

Último merge: **2026-12-09**, commit `42efce67b` (1361 commits de upstream). Conflictos: `.gitignore` (se conservan ambos bloques) y `cmd/server_foreground.go` (buffer de 8 de upstream). Arreglos que hizo falta agregar encima: `0a1978f30` (build tag `!no_sqlite` en `cmd/server_agent_api_test.go`) y `3a816dca2` (provisionador de pi solo DeepSeek, ver abajo).

Fallan también en upstream puro sobre robocop2, y por eso no se consideran del merge: tests que necesitan tmux o una PTY, binarios que deben ser de root, zona horaria/tzdata con Go 1.27, algunas esperas con tiempo, y 6 tests de `pkg/agent`.

## Qué agrega el fork

`git log --no-merges upstream/main..main` lista lo propio (62 commits al 2026-12-10). Por área:

- **Desk y store** (`desk/`, `.sldb/`): el fork es un repo con desk de deskops (identidad `scion`). Las tareas del fork viven ahí. Los cambios al desk se hacen con `deskops`, nunca a mano.
- **Plantillas y hook de deskops** (`45c4dbbaf`, `49ca174b3`, `6595bfd2c`, `27663bb2e`, `2c45fb93a`, `hooks/pre-start-deskops.sh`): plantillas de ejecutor y coordinador de desk; el hook pre-start instala sldb y deskops editables en el contenedor como el usuario del agente y arma el venv de tests de la tarea.
  El hook elige la fuente con `DESKOPS_TOOLS_SOURCE` (`auto` por defecto): `workspace` instala editable desde `$SCION_WORKSPACE/{sldb,deskops}` (SLDB_1); `git` instala desde `jpcosec/sldb` y `jpcosec/deskops` (públicos) en `SLDB_REF`/`DESKOPS_REF` (por defecto `main`), para desks fuera de SLDB_1 sin montar SLDB_1.
- **`scion build` por stdin** (`f6e623c69`): el contexto pasa por stdin porque el docker de snap no lee `~/.scion`.
- **Listener de agentes del hub** (`fc771c045`, `d355127db`, `7bd8862a9`, `27ea36b86`): `--agent-api-host/--agent-api-port` abren un listener solo de Hub API para los agentes, sin web ni dev-auth.
- **Harness de pi**:
  - `7163525f9`: bundle de harness-config de pi (DeepSeek Flash por defecto).
  - `1318fb842` y `3a816dca2`: pi acepta **solo `DEEPSEEK_API_KEY`**, tanto en `config.yaml` como en `provision.py`. Con la lista de upstream, Anthropic iba primero y un secreto `DEEPSEEK_API_KEY` terminaba enviado a Anthropic. Los tests de consistencia de upstream exigen que ambas listas coincidan.
  - `7b6a39cdc`: **Agent Plugins para pi** (upstream no lo soporta). Ver la sección "pi" de `docs-site/src/content/docs/local/agent-plugins.md` y `harnesses/pi/README.md`. Resumen: las skills del bundle van a `~/.pi/agent/skills/<plugin>/<skill>/` (se llaman `/skill:<plugin>:<skill>`), los servidores MCP a `~/.pi/agent/mcp.json` como `<plugin>-<servidor>`, leído por la extensión `mcp` que pi trae desde 0.99.0. Probado con pi 1.6.1 fuera de scion y, el 2026-12-14, dentro de un agente pi de scion en sldb-1 (plantilla con `pkg/agentplugin/testdata/scion-smoke`): la skill quedó en `~/.pi/agent/skills/scion-smoke/smoke-hello` y los dos servidores en `~/.pi/agent/mcp.json`. Con pi anterior a 0.99.0 el provisionador los salta con un aviso.
- **Hook del proyecto en start y restart** (`ef7c94f5a`, 2026-12-14): upstream solo mandaba `ProjectPreStartHookScript` al crear el agente; en start/resume y restart `pkg/agent/run.go` lo re-escribía vacío y borraba `30-project-custom`, así que tras `scion resume` el harness perdía deskops y sldb. El fork lo reenvía desde `AppliedConfig`; tests en `pkg/runtimebroker/project_hook_restart_test.go` y `pkg/hub/project_hook_restart_dispatch_test.go` (shard 8).

## robocop2

| Pieza | Dónde | Nota |
|---|---|---|
| Go | `~/.local/go` (1.27.3) | No hay sudo; PATH no-login: `export PATH=$HOME/.local/bin:$HOME/.local/go/bin:$PATH` |
| git | `~/.local/bin/git` (2.56.1) | **Requerido**: scion usa `git worktree add --relative-paths` (git ≥ 2.48). El `/usr/bin/git` 2.43 falla al crear el worktree de cada agente. El servidor debe arrancar con `~/.local/bin` primero en el PATH. |
| Binario | `~/.local/bin/scion` | `61a41213` (main, instalado el 2026-12-13; el anterior queda en `~/.local/bin/scion.1318fb84`). Se compila con `make web` y luego `go build -buildvcs=false -ldflags "$(./hack/version.sh)" ./cmd/scion`. |
| Servidor | `scion server start --enable-hub --enable-runtime-broker --enable-web` | Hub en `http://127.0.0.1:8080`, log `~/.scion/server.log`. Corre como servicio de usuario `scion-server.service` (`~/.config/systemd/user/`, habilitado, linger activo), así que arranca solo tras un reinicio de robocop2; el PATH del servicio pone `~/.local/bin` primero para usar git 2.56. Se instaló el 2026-12-15, después de que el reinicio de ese día lo botara (antes había caído con el del 2026-12-10). Reiniciar con `systemctl --user restart scion-server`; log en `journalctl --user -u scion-server`. Desde fuera de SLDB_1 se usa `scion --project sldb-1 ...` (el marcador `SLDB_1/.scion` es de formato viejo y el CLI lo rechaza dentro del directorio). |
| Settings | `~/.scion/settings.yaml` | `image_registry: ghcr.io/jpcosec` desde el 2026-12-14 (respaldo en `settings.yaml.bak-20261214`). Broker de mensajes: `telegram`. |
| Broker Telegram | `~/.local/bin/scion-plugin-telegram`, config `~/.scion/scion-telegram.yaml` | Configurado a medias; ver la tarea del desk. |
| Bridge A2A | `~/.local/bin/scion-a2a-bridge` | Compilado desde `extras/scion-a2a-bridge` el 2026-12-10. **No corre**: falta su `scion-a2a-bridge.yaml` (claves de cliente, proyectos expuestos) y TLS delante. Expone agentes a clientes A2A externos; entre agentes de scion se usa la mensajería del hub. |
| Imágenes | `ghcr.io/jpcosec/*:6bb122ff` y `:latest` (públicas, workflow `build-images.yml`, target `all`, linux/amd64, 2026-12-14). Las viejas siguen en el docker local: `ghcr.io/jpruizantonia/scion-base` y `scion-claude` (`f6e623c69`); de pi solo locales: `scion-pi:f6e623c69`, `local.scion/pi-autonomy:e9ba9e2-r2`, y en `localhost:5000` `scion-pi-fork` y `scion-pi-autonomy` (`e9ba9e2`). |

### Comportamiento probado el 2026-12-14 (binario `ef7c94f5a`, imágenes `6bb122ff`)

- start, stop y resume de un agente pi en `sldb-1`: funcionan, y el hook del proyecto vuelve a correr en cada start.
- `reincarnate` **no aplica a `sldb-1`**: upstream lo exige así ("reincarnate requires a clone-per-agent, shared-workspace or hub-managed workspace") y `sldb-1` usa worktree por agente. Para cambiar la configuración de un agente ahí: borrarlo y crearlo de nuevo.
- **Las plantillas ya no montan volúmenes**: upstream ignora `image`, `resources`, `volumes`, `kubernetes`, `hub` y `telemetry` en `scion-agent.yaml` (y `env` queda como último recurso). La plantilla `ir-executor` de specir declara `/mnt/ssd/proyectos/SLDB_1` y `/dev/shm` y hoy no se montan. Pasados con `scion start --config <inline.yaml>` sí: el agente corre con uid 1001 y respeta el lock `/dev/shm/sldb1-tests.lock` (rc 1 sostenido, rc 0 libre). `deskops runtime template` ya escribe esos volúmenes en un `scion-env.yaml` y `deskops dispatch` lo pasa con `--config`; en specir ese archivo es `/mnt/ssd/proyectos/SLDB_1/.bootstrap/ir-scion-env.yaml` (`dispatch.env_config`), que ya monta `/dev/shm`; lanzar la plantilla a mano sin `--config` no lo monta.
- El harness-config `pi` de robocop2 apunta a `ghcr.io/jpcosec/scion-pi:6bb122ff` (pi 1.6.1). Con el nombre corto `scion-pi:latest` Docker tomaba la imagen local vieja del 16-11 (pi 0.73.1, sin Agent Plugins). Respaldo en `~/.scion/harness-configs/pi/config.yaml.bak-20261214`; sincronizado al hub con `scion harness-config sync pi`.

### herdr

- robocop2 tiene herdr **0.9.5** (actualizado el 2026-12-10 con `herdr update --handoff`, que conserva los paneles vivos).
- Plugin **`herdr-scion`** enlazado desde este repo: `herdr plugin link /mnt/ssd/proyectos/SLDB_1/scion/extras/herdr-scion`. Acciones: Attach, Start, Dashboard (pide herdr ≥ 0.9.1) y Refresh. Al ser un `link`, sigue el código de `extras/herdr-scion` en `main`.
- Para verlo desde la laptop: `herdr --remote robocop2`, con el herdr local en la misma versión.

## Pendiente

- **Imágenes de pi propias**: `scion-pi` ya sale de `ghcr.io/jpcosec`; `pi-autonomy` sigue siendo una imagen local vieja (`local.scion/pi-autonomy:e9ba9e2-r2`) sin la capacidad `netns-setup`.
- **Prueba de Agent Plugins dentro de un agente pi** de scion, después de los dos puntos anteriores.
- **Brokers**: tareas `task-iniciar-el-broker-de-telegram-del-hub-en-robocop2` y `task-iniciar-el-broker-de-discord-del-hub-en-robocop2` (esta depende también de `task-decision-de-jp-que-canales-de-discord-...`).
- **agent-viz** (`extras/agent-viz`) solo lee logs exportados de Google Cloud Logging; usarlo con el hub local requiere adaptar su parser.

## Decisiones de JP

| Fecha | Decisión |
|---|---|
| 2026-12-09 | Fusionar upstream entero en el fork (no solo `extras/herdr-scion`); herdr en la última versión. Hecho en `42efce67b`; herdr 0.9.5. |
| 2026-12-14 | `extras/scion-discord` se instala, en el hub de robocop2, junto a Telegram. Canales y credenciales del bot se definen al iniciar el broker. |
| 2026-12-14 | Tope de **3 agentes** en paralelo para el concilio y las pruebas sin contexto en robocop2. |
| 2026-12-14 | Telegram: JP crea un bot nuevo y escribe el token en `~/.scion/scion-telegram.yaml` de robocop2. |
