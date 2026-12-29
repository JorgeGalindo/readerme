# readerme

Lector personal con siete pestañas (Portadas, Main, España, Thinktanks, Papers, IA, Revista) y mercados de predicción.

Desde noviembre de 2026 nada de lo que corre en Vercel llama a una API de pago. Las partes con IA las hace el Mac mini cada mañana con `claude -p`, que va con la suscripción de Claude, no con créditos de la API: el radar y el briefing de España y, desde diciembre de 2026, un resumen en audio de cada pestaña (menos IA y Revista) con voz de ElevenLabs. Si el mini no las hace, las pestañas se actualizan igual, sin radar ni audio. El texto generado del botón Compartir se quitó.

Los datos viven en Redis (Upstash, el mismo del registro de leídos). Hasta el 5 de diciembre de 2026 estaban en Vercel Blob, y el plan Hobby suspendió el almacén por pasarse del cupo: cada petición en frío listaba el almacén entero, que es la operación cara. La web se quedó en blanco hasta el cambio.

## Aspecto

Desde el 29 de diciembre de 2026: negro de noche y papel de día (según el sistema), una sola letra, DM Mono, que se sirve desde `static/letras/` (licencia OFL), y sin más color que un punto rojo, el del icono: lo que destaca, destaca por más claro o más oscuro. El icono (`static/icono.svg` y sus PNG) es una r hecha con las ondas del símbolo de los feeds: el trazo mide un módulo, el hueco otro y el punto dos. Hace pareja con la p de podcastme, hecha con los anillos del símbolo de los podcasts. La Revista conserva su letra de libro.

Las listas son filas, no tarjetas: el título entero, la fuente y dos botones. En Main los artículos van por días, y los mercados son una tira que se desliza de lado (en pantalla ancha, una cuadrícula), así que el primer artículo se ve sin bajar. Las siete pestañas caben en una fila desde 320 px y se quedan arriba al bajar, salvo en la Revista. Todas las páginas salen de `templates/_base.html`, y las listas, de `_lista.html`.

## Cómo funciona

```
Vercel, 02:00 UTC (/api/nightly/curate, sin modelos)
  data/feeds.json ─► rss.py ─► curator.py ─► main.json ──────────────► /main
  perfil de Substack ─► substack.py ─┘ (solo Main)
                            ├► thinktanks.py ─► thinktanks.json ─────► /thinktanks
                            ├► papers.py ─► papers.json ─────────────► /papers
                            └► ia.py ─► ia.json ─────────────────────► /ia
  spain.py (RSS medios + prensa internacional) ─► spain.json ────────► /espana
  markets.py (Polymarket Gamma + Data API) ─► markets_main.json / markets.json

Mac mini, 07:00 y 09:30 (launchd com.jorge.readerme-ia)
  spain_ai.py: spain.json + markets.json ─► claude -p ─► spain.json
               (radar de 10 noticias con su frase + briefing en texto)
  audio_ai.py: lo nuevo de cada pestaña ─► claude -p (guiones) ─► ElevenLabs
               ─► audio/<pestaña>-<fecha>.mp3 + audio.json ─► reproductor en la pestaña

Mac mini, los viernes (repo privado `viernes`, después de mandar el número al Kindle)
  revista.py: el EPUB ─► revista.json + revista/<imagen> ────────────► /revista

Al abrir Portadas: /api/portadas/<medio>, una petición por periódico
```

## Pestañas

### Portadas (`/`)

La primera pestaña: medio y titular principal enlazado. Al abrirla, y al volver a la app, se consultan de nuevo las portadas si lo guardado tiene más de tres minutos; el botón **Actualizar** fuerza la consulta. Cada periódico es una petición propia (`/api/portadas/<id>`), así que cada fila se rellena en cuanto su medio responde y un medio lento no retiene a los demás. Mientras se actualiza, el titular anterior se ve atenuado. Si un medio no responde, rechaza al servidor (El País da un 403 a ratos) o cambia su HTML, se queda su último titular durante tres horas; después, «No disponible · abrir portada». El motivo queda en el registro de Vercel.

La última consulta se guarda en este navegador. En iOS, al volver a la app, se abre Portadas; lo mismo al regresar de una noticia.

Incluye El País, El Mundo, El Confidencial, The Objective, ABC, elDiario.es, La Razón, La Vanguardia, ARA, El Español, Público, 20minutos, infoLibre y Vozpópuli. El Periódico y El Periódico de España se quitaron el 7 de noviembre de 2026: responden 406 a este cliente y su fila solo decía «No disponible». Los selectores de apertura viven en `portadas.py`; El Mundo exige además que el enlace tenga fecha en la ruta, porque encima de la apertura pone un carrusel de juegos con el mismo marcado. No se sustituye la apertura por el último artículo de un RSS.

Las funciones corren en París (`cdg1`, en `vercel.json`): más cerca de los periódicos y de quien lee, y con IP europea, porque desde EE. UU. El País sirve su edición América.

### Main (`/main`)
- **Mercados de predicción**: ocho eventos de Polymarket, dos por tema (geopolítica, economía, elecciones, IA). Ver «Mercados».
- **Artículos**: orden cronológico. No hay scoring: lo que entra por RSS aparece aquí, y ahí van todas las suscripciones de Substack de Jorge. Ver «Fuentes».
- Cada fila: el título enlaza **directamente a la fuente original** (sin página intermedia), el botón de compartir abre la hoja del sistema con título y enlace (o los copia si no la hay) y el del círculo la marca como leída: la oculta y la apunta en el ledger. **Marcar todo** hace lo mismo con el día o la fuente entera y deja siete segundos para deshacerlo.

> **Por qué no es standalone en iOS.** Los templates omiten a propósito
> `apple-mobile-web-app-capable`, y el manifiesto dice `browser`. En modo standalone (icono en la pantalla de
> inicio) iOS abre todo enlace saliente en un web view embebido, donde los
> Universal Links no llegan nunca a la app de destino — comprobado en iPhone.
> Corriendo en Safari, en cambio, tocar un post de Substack abre la app de
> Substack: todos los dominios de `feeds.json`, también los propios
> (noahpinion.blog, astralcodexten.com…), sirven el `apple-app-site-association`
> con `/p/*`. En iOS 26 hay que añadir el icono con **"Abrir como app web"
> desactivado** para que abra en Safari.
>
> Por lo mismo, los enlaces de titular van **sin `target="_blank"`**: abrir en
> pestaña nueva es una causa documentada de que el Universal Link no llegue a
> la app.
>
> **Y el AASA del dominio no basta.** El apretón de manos tiene dos lados: el
> dominio declara la app *y* la app declara el dominio (entitlement
> `Associated Domains`, lista fija dentro del binario). Substack sirve el AASA
> en cada dominio propio, pero su app solo puede reclamar `substack.com`,
> `*.substack.com` y `open.substack.com` — no los cientos de miles de dominios
> de sus publicaciones. Por eso `substack.py` reescribe los posts de dominio
> propio a `open.substack.com/pub/<publicación>/p/<slug>`, que sí abre la app
> y cae a la web si no está instalada. Los posts ya alojados en
> `*.substack.com` se dejan intactos: la app reclama ese comodín.

### España (`/espana`)
- **Briefing de hoy**: texto de 250-350 palabras escrito en el mini (mercados y noticias). Solo aparece si es del ciclo de hoy.
- **Mercados**: los seis eventos de Polymarket sobre España con más volumen.
- **Lo que se dice fuera**: Economist, FT, Politico Europe (por Google News, con España en el titular), Guardian (filtro España).
- **Radar de riesgo político**: diez noticias de medios españoles. Con el mini, elegidas por Claude con una frase orientada a riesgo político; sin él, el último titular de cada medio por turnos, con un aviso.

### Thinktanks (`/thinktanks`)
- 3 subsecciones:
  - **Classic**: Tony Blair Institute (por Google News, porque su web responde 429 a los servidores), European Policy Centre (HTML scraper).
  - **España**: Elcano, Fedea, BBVA Research (scraper).
  - **Abundance**: Progress Ireland, Abundance Institute. El Center for Growth and Opportunity se quitó en diciembre de 2026: no publica desde abril de 2025.

### Papers (`/papers`)
- NBER (Education / Children / Political Economy), Banco de España, VoxEU/CEPR. Lista cronológica por fuente, sin scoring. IZA se quitó en noviembre de 2026: llegaba por politepol.com, que ya no existe, y IZA no tiene RSS propio.

### IA (`/ia`)
- Lo que publican los laboratorios y quienes los miden o evalúan, una sección por fuente en el orden de `feeds.json`, con todo lo de los últimos 30 días: OpenAI, Anthropic, METR, Epoch AI, AI Security Institute (Reino Unido) y Google DeepMind.
- **OpenAI**: su RSS sin los casos de clientes ni los cursos (`"exclude": ["/business/", "/policies/"]`), que en diciembre de 2026 eran un tercio de lo que publica.
- **Anthropic** no tiene RSS. `rss.py` lee el JSON que traen sus páginas de noticias, investigación, Institute e ingeniería (`feed_type: anthropic`); ahí salen también los informes del Economic Index.
- **AI Security Institute** tampoco: se lee la página de su blog (`feed_type: cards`).

### Revista (`/revista`)
- El último número de «Viernes», la revista semanal que el mini monta y manda al Kindle (repo privado `viernes`): la portada y el sumario, y una página por artículo con enlace al siguiente. Un número nuevo sustituye al anterior.
- `revista.py` abre el EPUB y deja en Redis el texto de todas las páginas (`revista.json`) y cada imagen con su huella por nombre (`revista/<sha>.jpg`). Primero suben las imágenes y al final el texto, así que la pestaña enseña siempre un número entero. Lo lanza `viernes.py` cada viernes; a mano: `.venv/bin/python revista.py "<ruta del .epub>"`.
- Los artículos son de sus autores: el contenido no pasa por este repo, que es público, y las páginas llevan `X-Robots-Tag: noindex` para que no salgan en los buscadores. También llevan una CSP que impide ejecutar o cargar nada que venga dentro de un artículo.
- No carga `home.js`, que en iOS devuelve a Portadas al reabrir la app y al volver atrás en el historial: aquí se lee largo y se vuelve del artículo al sumario.

## Fuentes

`data/feeds.json` tiene una línea por fuente. `feed_type` dice cómo se lee: sin él, RSS o Atom; `cards`, una página de listado con una tarjeta por publicación (`path` es el trozo de URL que comparten); `google_news`, el RSS público de Google News limitado a un sitio, para los que rechazan a los servidores; `anthropic` y `scrape_epc`, sus casos propios.

Main lee además todas las suscripciones de Substack de Jorge. Cada noche `substack.py` pide la lista a su perfil público, y una suscripción nueva entra sola, sin tocar `feeds.json`; las que ya están en ese fichero, con cualquiera de sus dos dominios, no se repiten. Si el perfil no responde vale la última lista buena (`substack_subs.json`).

De cada fuente entra lo que haya por encima del último artículo visto. Si ese artículo no está en el feed, porque la fuente es nueva o porque el autor lo borró, entra solo la última semana (`FIRST_DAYS`): lo demás es archivo.

Cada pasada nocturna guarda en `sources.json` qué ha dado cada fuente, también Polymarket: «12 items» o «error: …». Hace falta porque hay sitios que responden a un portátil y rechazan a Vercel, y una fuente que falla allí no se nota en la web. Para verlo:

```bash
curl -H "Authorization: Bearer $CRON_SECRET" https://readerme.vercel.app/api/store/sources.json
```

## Mercados

Hasta noviembre de 2026 los mercados eran una lista fija de *token ids*. Se resolvían («Fed baja en junio», «elecciones anticipadas antes del 30 de junio») y la página los seguía enseñando al 0 % con el gráfico vacío. Ahora `markets.py` pide cada noche a la API Gamma de Polymarket los eventos abiertos con más volumen en 24 horas de cada etiqueta (`geopolitics`, `economy`, `world-elections`, `ai`; `spain` para España) y aplica estas reglas:

- el evento debe seguir abierto, cerrar dentro de más de un día y superar un mínimo de volumen, así que el ruido del tipo «gas prices on November 7» se cae solo;
- se descartan los distritos de una elección («Spain General Election: Biscay Winner») y, en elecciones, las primarias de EE. UU. («Nominee»);
- dentro de un evento solo cuentan los mercados vivos: fuera los marcadores («Person H»), los cerrados y los que vencen en menos de un día, y en los de varias opciones las que no llegan al 1 %;
- cada tarjeta enseña hasta tres opciones, de más a menos probable, y debajo sus líneas del último mes, que dibuja `sparks` en `server.py`; una opción con menos de cinco días de histórico no se dibuja. Las escaleras de fechas («Sánchez out by…?») son acumuladas y van en orden de calendario.

El histórico de 30 días sale de la API de datos de Polymarket (`/v2/prices-history`), de uno en uno. Hasta diciembre de 2026 salía del CLOB, que retiró esa ruta el día 11: los gráficos desaparecieron sin aviso y los reintentos se llevaban casi cuatro de los cinco minutos de la nightly. Por eso ahora un rechazo definitivo no se reintenta, cada lista tiene 30 segundos como mucho para los históricos (`HISTORY_BUDGET`) y lo que falte queda en `sources.json`. Si una noche no llega ningún evento, se conserva el fichero anterior.

## IA en el mini

`spain_ai.py` lee `spain.json` y `markets.json` de Redis, manda las candidatas a `claude -p` (modelo `claude-sonnet-5-5`, sin herramientas, salida validada con `--json-schema`) y vuelve a escribir `spain.json` con el radar y el briefing. Si ya está hecho para el ciclo de hoy no repite (`--force` para rehacerlo). Si la nightly reescribe el fichero mientras Claude responde, no pisa nada y lo deja para la siguiente pasada. Un fallo deja una notificación en el Mac y una línea en `~/Library/Logs/readerme-ia.log`.

Instalación en el mini:

```bash
cd ~/repos/readerme
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
vercel env pull --environment=production .env.local   # trae CRON_SECRET: el mini lee y escribe por /api/store
cp ops/com.jorge.readerme-ia.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.jorge.readerme-ia.plist
.venv/bin/python spain_ai.py          # prueba a mano
```

## Resúmenes en audio

`audio_ai.py` corre en el mini justo después de `spain_ai.py`. Para cada pestaña con algo nuevo desde su último audio (España: el briefing de hoy; Main, Thinktanks y Papers: lo que no se ha resumido antes y tiene menos de una semana), una sola llamada a `claude -p` escribe guiones de 60-75 segundos en castellano hablado, y ElevenLabs Flash v2.5 los lee (mp3 de 32 kbps). Cada pestaña enseña arriba un reproductor, con el texto desplegable y controles en la pantalla de bloqueo, solo si el audio es de hoy (hora de Madrid). Los mp3 los sirve `/audio/<nombre>` con soporte de rangos, que Safari necesita.

Gasto, comprobado contra el plan de ElevenLabs en cada pasada (`/v1/user/subscription`):
- readerme gasta como mucho `READERME_AUDIO_CAP` créditos por periodo de facturación (30.000 por defecto; la cuenta va en `audio_ledger.json`);
- nunca deja la cuenta por debajo de `READERME_AUDIO_RESERVE` (40 % del plan), para que los explainers tengan su parte;
- el gasto se apunta con la cabecera `character-cost` de cada audio: la primera pasada (10-dic-2026) costó unos 240 créditos por pestaña, menos de 1.000 al día con las cuatro.
Si una pestaña no cabe, se queda sin audio y lo dice el log. La clave actual no tiene el permiso `user_read`: sin él no se ve el plan, el periodo es el mes natural y solo cuenta el tope. 

La voz es siempre de España: Inés, del catálogo de ElevenLabs, femenina, grave y calmada; de reserva, Maite Jiménez y Marina. Están en `VOICES`, en `audio_ai.py`, con la velocidad de cada una. El acento lo pone la voz, no el parámetro de idioma: hasta el 26-dic-2026 se usaba Charlotte, que decía la «c/z» como «s», y ese día su código llevaba ya a otra voz, inglesa («Helen»). Por eso, antes de cada locución, `audio_ai.py` comprueba que la voz sigue etiquetada como peninsular; si no, pasa a la siguiente, y si no queda ninguna falla y avisa. Inés salió de 86 voces femeninas peninsulares: de las cuatro que leyeron el mismo párrafo es la de tono más bajo (133 Hz) y la que más separa la «c/z» de la «s». La clave sale de `ELEVENLABS_API_KEY` o del Llavero (servicio `elevenlabs-api-key`).

```bash
.venv/bin/python audio_ai.py --dry-run   # guiones y coste estimado, sin audio
.venv/bin/python audio_ai.py --force     # rehace pestañas ya leídas hoy
.venv/bin/python audio_ai.py --force --only main papers   # solo esas pestañas
```

## Ciclo diario

Vercel Cron, una sola llamada bajo el límite de 300 s por función:

- **02:00 UTC** → `/api/nightly/curate`
  1. Main RSS deltas → main.json
  2. Polymarket Main → markets_main.json
  3. España (RSS) → spain.json
  4. Thinktanks (RSS por subtag + scrape BBVA)
  5. Papers (RSS)
  6. IA (RSS + páginas de Anthropic y AI Security Institute)
  7. Polymarket España → markets.json

Disparable manualmente con `Authorization: Bearer $CRON_SECRET`; con `?only=ia,papers` corre solo esos pasos. Después, a las 07:00 hora local, el mini añade el radar y el briefing.

## Setup

```bash
cd readerme
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

En local no hace falta ninguna clave: los datos viven en disco bajo `data/`.

Producción en Vercel (`https://readerme.vercel.app`) usa:
- `KV_REST_API_URL` / `KV_REST_API_TOKEN`: Upstash Redis (los JSON de la nightly, los mp3 y el read ledger)
- `CRON_SECRET`: protege `/api/nightly/*`

`ANTHROPIC_API_KEY`, `OPENAI_API_KEY` y `OPENAI_TTS_VOICE` ya no se usan.

`BLOB_READ_WRITE_TOKEN` ya no se usa. Si no hay `KV_REST_API_URL` en el entorno, `storage.py` cae al filesystem
local automáticamente: `python run.py serve` y `python run.py nightly` siguen
funcionando igual sin tocar nada.

El avance de los feeds RSS se confirma después de guardar `main.json`. Si falla ese guardado, las noticias se vuelven a recoger en el próximo intento; si falla la confirmación, se deduplican al reintentarlo. Los artefactos locales y el registro de lecturas se sustituyen de forma atómica para conservar la copia anterior ante una escritura fallida.

Marcar como leído guarda una cola pendiente en el navegador antes de ocultar la fila. «Marcar todo» la oculta también en el acto, pero no pasa a la cola hasta que ya no se puede deshacer o se sale de la página. Las lecturas se envían en orden y se reintentan al abrir otra página, recuperar la conexión, volver a la pestaña o tras un fallo temporal. Si el navegador impide guardar datos locales, la tarjeta permanece visible hasta que el servidor confirme. Al terminar la lista aparece «Todo leído por ahora» y se ocultan las secciones vacías.

«Borrar leídos» espera al guardado en curso y comprueba que el servidor haya borrado el registro antes de eliminar la copia local y recargar. Si falla, conserva las lecturas y permite reintentar. En producción, un fallo de Redis devuelve un error recuperable: no se anuncia éxito guardando en un archivo temporal de la función. `static/read.js` comparte este comportamiento entre las cuatro páginas y normaliza las URL con los mismos casos de prueba que Python.

## Uso

```bash
.venv/bin/python run.py nightly   # ciclo completo
.venv/bin/python run.py curate    # solo Main
.venv/bin/python run.py curate-spain
.venv/bin/python run.py serve --port 8080
```

## Estructura

```
readerme/
├── run.py            # CLI
├── curator.py        # Main: RSS deltas → main.json
├── rss.py            # parsers (RSS/Atom, cards, anthropic, scrape_epc) + registro de fallos
├── thinktanks.py     # /thinktanks
├── papers.py         # /papers
├── ia.py             # /ia
├── substack.py       # suscripciones de su perfil + posts de dominio propio -> open.substack.com
├── revista.py        # /revista: el EPUB de «Viernes» → Redis, en el mini
├── spain.py          # /espana: RSS y radar sin modelo
├── spain_ai.py       # radar + briefing con `claude -p`, corre en el mini
├── audio_ai.py       # resumen en audio por pestaña: `claude -p` + ElevenLabs, en el mini
├── markets.py        # Polymarket: selección automática (Main + España)
├── portadas.py       # titular de apertura de cada periódico
├── nightly.py        # CLI nocturno (dev local)
├── server.py         # Flask + rutas /api/portadas/<id>, /api/read, /api/nightly/curate
├── app.py            # entry point para Vercel (re-exporta server.app)
├── storage.py        # adaptador Redis (prod) / filesystem (dev)
├── read_store.py     # adaptador KV (prod) / JSON local (dev)
├── templates/        # portadas, index, espana, thinktanks, papers, ia, revista; el esqueleto, _base; macros _lista, _nav, _markets, _audio, _iconos
├── static/           # style.css, revista.css, portadas.js, share.js, read.js, home.js, audio.js, el icono y letras/
├── ops/              # plist de launchd del mini
├── data/             # feeds.json + profile.json (config); outputs en Redis
├── vercel.json       # región cdg1 + cron (02:00 UTC)
└── requirements.txt
```

## API endpoints

| Endpoint | Método | Descripción |
|----------|--------|-------------|
| `/` | GET | Portadas, pestaña inicial |
| `/main` | GET | Main |
| `/api/portadas/<id>` | GET | Titular de apertura de un periódico, consultado ahora |
| `/espana` | GET | España |
| `/thinktanks` | GET | Thinktanks |
| `/papers` | GET | Papers |
| `/ia` | GET | IA |
| `/revista`, `/revista/<página>` | GET | Portada y sumario del número de la semana, o una de sus páginas |
| `/revista/img/<nombre>` | GET | Imagen del número |
| `/audio/<nombre>` | GET | mp3 del resumen de una pestaña (admite rangos) |
| `/api/store/<nombre>` | GET/PUT/DELETE | Ficheros para el mini, con `CRON_SECRET` (Vercel no deja bajar las claves de Redis) |
| `/api/read` | POST | Marcar URL como leída (KV ledger) |
| `/api/read/clear` | POST | Vaciar ledger |
| `/api/nightly/curate` | GET | Cron nocturno — fetch + curate |

## Pruebas locales

Con las dependencias de Python instaladas y Node disponible:

```bash
python3 -B -m unittest discover -s tests -v
node --test tests/*.test.mjs
```

Estas pruebas simulan fallos de persistencia, cola de lecturas, reintentos, borrado, la hoja de compartir y acceso denegado al almacenamiento o al portapapeles, además de la carga de Portadas por medio, la selección de mercados y el paso del mini (sin llamar a `claude`). También comprueban las claves URL y los endpoints de lectura. Usan datos ficticios, sin llamadas a las APIs externas; los ficheros temporales permanecen dentro de `tests/`.

## Stack

Python 3.13 · Flask en Vercel Functions (cdg1) · Upstash Redis (artefactos y read ledger) · Vercel Cron · `claude -p` en el Mac mini (radar, briefing y guiones) · ElevenLabs Flash v2.5 · Polymarket Gamma + Data API · httpx + BeautifulSoup + lxml.
