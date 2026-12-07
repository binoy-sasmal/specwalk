# Third-party fixtures

## github-schema.docs.graphql

- **What:** GitHub's public GraphQL schema, unmodified.
- **Source:** https://docs.github.com/public/fpt/schema.docs.graphql, retrieved 2026-12-07.
- **SHA-256:** `2d1e72e608b866a977e522db4e6f3d2fe7950af9f4a5def843939757718a1277`
- **Copyright:** GitHub, Inc.
- **Licence:** the github/docs repository is dual-licensed:
  - CC-BY 4.0 (https://creativecommons.org/licenses/by/4.0/) for its `assets/`, `content/` and `data/` folders;
  - MIT for its code.

  The schema is generated under `src/graphql/`, so MIT most likely applies. This notice meets both: it gives attribution and the source, says the file is unmodified, and includes the MIT licence text below.
- **Used for:** offline validation of Specwalk's GraphQL queries, in tests only (ADR 0023). It is not shipped with Specwalk.

### MIT License

Copyright (c) GitHub, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
