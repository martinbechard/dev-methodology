// Copyright (c) 2026 Martin.Bechard@DevConsult.ca
// AI attribution: Generated with AI assistance.
// Responsibility: Mounts the React dashboard in strict mode.

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./react-dashboard.css";

const root = document.getElementById("root");
if (!root) throw new Error("Dashboard root is unavailable");
createRoot(root).render(<StrictMode><App /></StrictMode>);
