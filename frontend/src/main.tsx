import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App.tsx";
import "./styles.css";
import { initialLang, setLang } from "./lib/i18n.ts";

setLang(initialLang());
document.documentElement.lang = initialLang();

const el = document.getElementById("root");
if (!el) throw new Error("#root fehlt");
createRoot(el).render(<StrictMode><App /></StrictMode>);
