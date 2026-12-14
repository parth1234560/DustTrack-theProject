# DustTrack frontend

The website that inspectors and supervisors use. It is a React app, built into static files and served by Nginx.

The browser talks to one address only. Nginx serves the pages and passes every `/api` request to the [backend](../backend). The AI service and the database cannot be reached from here.

```mermaid
flowchart LR
  u([Browser]) -->|pages| n[Nginx :8080]
  u -->|/api/*| n
  n -->|/api/*| b[backend :8000]
```

## What each file does

### `src/`: the app

| File | Job |
| --- | --- |
| [`main.jsx`](src/main.jsx) | Starts React and loads the styles |
| [`App.jsx`](src/App.jsx) | Shows the login page or the right dashboard for the user's role; also draws the header and footer |
| [`api.js`](src/api.js) | The only file that calls the backend: adds the token, handles errors and keeps the session |
| [`styles.css`](src/styles.css) | All colours, layout and mobile styles |

### `src/components/`: the screens

| File | Job |
| --- | --- |
| [`Login.jsx`](src/components/Login.jsx) | Sign-in page |
| [`InspectorDashboard.jsx`](src/components/InspectorDashboard.jsx) | Inspector's page: choose a road, upload a photo, follow the progress and see past inspections |
| [`SupervisorDashboard.jsx`](src/components/SupervisorDashboard.jsx) | Supervisor's page: totals, charts, top-priority roads and a filterable inspection list |
| [`RoadManager.jsx`](src/components/RoadManager.jsx) | Road table and the "Add road" form, shown to supervisors |
| [`InspectionDetail.jsx`](src/components/InspectionDetail.jsx) | One inspection in full: photo, AI result, score breakdown, review form and retry button |
| [`ui.jsx`](src/components/ui.jsx) | Small shared pieces: badges, error banner, spinner, pop-up window and protected images |

### `src/lib/`: helpers

| File | Job |
| --- | --- |
| [`image.js`](src/lib/image.js) | Shrinks a photo that is over 3.75 MB before upload |
| [`useInspection.js`](src/lib/useInspection.js) | Loads one inspection and keeps checking until it is finished |
| [`format.js`](src/lib/format.js) | Formats dates and labels |

### Build and server files

| File | Job |
| --- | --- |
| [`index.html`](index.html) | The single HTML page that React fills in |
| [`vite.config.js`](vite.config.js) | Build settings |
| [`package.json`](package.json) | Packages and commands; `package-lock.json` fixes the exact versions |
| [`Dockerfile`](Dockerfile) | Builds the app with Node, then copies only the result into a small Nginx image that runs as non-root |
| [`nginx/default.conf.template`](nginx/default.conf.template) | Serves the files, forwards `/api`, sets caching and answers `/healthz` |
| [`nginx/security-headers.conf`](nginx/security-headers.conf) | Security headers, such as blocking outside scripts and framing |
| [`.dockerignore`](.dockerignore) | Files to keep out of the Docker build |

## What happens when an inspector submits a photo

1. `image.js` shrinks the photo if it is too large.
2. `api.js` asks for an upload slot, sends the photo, then submits the inspection.
3. `InspectorDashboard.jsx` checks for the result every 2 seconds, for up to 6 minutes.
4. The assessment and priority score appear on the page.

## Build it

```bash
npm ci
npm run build      # result in dist/
```

Needs Node 22.12 or newer. To run the whole app on your machine, use the [`local-setup`](https://github.com/parth1234560/DustTrack-theProject/tree/local-setup) branch.

| Setting | Default | Purpose |
| --- | --- | --- |
| `BACKEND_URL` | `http://backend:8000` | Where Nginx sends `/api`; read when the container starts |
| `VITE_API_BASE_URL` | `/api` | API address in the browser; fixed at build time |

## Good to know

- **The session ends with the tab.** It is kept in `sessionStorage`, and an expired or rejected token returns the user to the login page.
- **The browser's checks are for convenience.** The backend checks every role and every photo again.
- **Photos need the token too,** so `ui.jsx` loads them through the API instead of a plain image link.
