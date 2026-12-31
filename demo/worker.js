import { loadPyodide } from "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.mjs";

const say = (stage) => postMessage({ stage });
let ready;

async function start() {
  say("Загружаю Python…");
  const py = await loadPyodide({ env: { RAPIDFUZZ_IMPLEMENTATION: "python", HOME: "/home/pyodide" } });
  say("Загружаю библиотеки…");
  await py.loadPackage(["pydantic", "jinja2"]);
  say("Запускаю правила…");
  const zip = await fetch("py.zip");
  if (!zip.ok) throw new Error("py.zip: " + zip.status);
  py.unpackArchive(await zip.arrayBuffer(), "zip", { extractDir: "/home/pyodide" });
  return py.pyimport("bridge");
}

onmessage = async ({ data: { id, fn, args } }) => {
  try {
    ready ??= start();
    const bridge = await ready;
    postMessage({ id, result: JSON.parse(bridge[fn](...args)) });
  } catch (e) {
    ready = undefined; // a failed download can be retried
    postMessage({ id, error: String(e.message || e) });
  }
};
