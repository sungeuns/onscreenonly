# onscreenonly

[한국어 안내](START.ko.md)

The ZIP contains the launcher and its locked Node packages. Extract the entire archive before use.

## Read the example locally

You need Node.js 20+, Python 3.9+ and a recent Chrome, Chromium or Edge. The demo uses local files and needs no Git checkout, npm install, API key or account. Open a terminal in the folder containing this file.

```sh
node bin/onscreenonly.cjs demo
```

Find the postponed draft in the first output. The second should retain version 2.4 and the Linux and macOS packages, with a final count of `4 text nodes checked, 1 rejected`.

## Try a file

```sh
node bin/onscreenonly.cjs read --verify-pixels onscreenonly/release-notes.html
```

For long Markdown documents, set `ONSCREENONLY_LONG_MARKDOWN=1` before launch to allow up to 48,000 CSS pixels. Larger pages can require more memory.

Replace the path with a local Markdown or HTML file. Quote paths containing spaces. Web targets require network access. Visible instructions can still reach the output. Review the result before using it.

## Check your browser

```sh
node bin/onscreenonly.cjs doctor
```

Set `ONSCREENONLY_CHROMIUM` to the path of your browser executable if detection fails. Install fonts for the languages you use. Missing glyphs can cause the reader to drop text.

## Run the included MCP server

Set the client command to `node`. Pass the absolute path to `bin/onscreenonly.cjs` as the first argument, then `mcp` and `--verify-pixels`. The server reads public URLs by default and refuses local files. Your agent may send tool results to its model.

[Documentation](https://github.com/sungeuns/onscreenonly/blob/v0.1.0/README.md) · [Bundled packages and notices](THIRD_PARTY.md)
