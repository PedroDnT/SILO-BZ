# SILO-BZ diagrams

Download an HTML file and open it in a browser. Each diagram includes its viewer. The adjacent `candidate.json` holds the editable model and pins the source revision.

- [Runtime architecture](architecture/silo-bz.html) follows one path from scheduled ingestion through the database to the read API.
- [Capability tree](tree/silo-capabilities.html) groups selected directories by responsibility.
- [Payment types](class/silo-payments.html) shows the calls for per-request payments and subscriptions. The x402 interface summarizes two exported functions. It exists only in the diagram.

To rebuild a diagram from the repository root, use [Archify](https://github.com/tt-a1i/archify/tree/3383334ae2d443457af080e4f611e94c26cf12a6) with the corresponding directory name as the diagram type.

```sh
archify render tree docs/architecture/diagrams/tree/candidate.json docs/architecture/diagrams/tree/silo-capabilities.html --repo-root . --quality showcase
```

To generate a local Python architecture diagnosis, run the following command with a fresh output directory.

```sh
archify code-analysis prepare . --ir docs/architecture/diagrams/architecture/candidate.json --out .archify/diagnosis --language py --locale en
```
