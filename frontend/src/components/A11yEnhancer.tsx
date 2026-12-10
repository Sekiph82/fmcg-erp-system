"use client";

import { useEffect } from "react";
import { tx } from "@/lib/i18n/core";

// M52.S01.T008 (WCAG 1.3.1 / 2.1.1 / 2.1.2 / 2.4.3 / 4.1.2). The app has ~230 hand-built `fixed inset-0` overlays, ~2,000 form controls
// labelled by a neighbouring element and ~160 clickable non-buttons. Rather than touch every page, one observer repairs the DOM:
//  1. overlays get dialog semantics, focus moves in, Tab stays inside the top-most one, Escape presses its own Close/Cancel button,
//     and focus returns to the opener when it goes away;
//  2. a form control without an accessible name takes it from its placeholder, the label/heading right before it, or its table column;
//  3. a symbol-only button (x, check, arrows) gets a name; a `cursor-pointer` element with no interactive child becomes a keyboard button.
//  4. a scroll box whose content overflows and holds nothing focusable becomes a tab stop, so the keyboard can scroll it (axe scrollable-region-focusable).
// Names come from text already on screen (already localized), so nothing here is translated except the generic fallbacks.
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]):not([type="hidden"]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';
const CLOSE = /^(close|dismiss|×|✕|✖|x)$/i;
const SYMBOL = /^[\s×✕✖✗✓✔+\-−–—*★☆▲▼▶◀↑↓←→⋮⋯…•·✎✏🗑]+$/u;
const SKIP_NAME = new Set(["hidden", "submit", "button", "reset", "image"]);

const visible = (el: HTMLElement) => el.getClientRects().length > 0;
const textOf = (el: Element | null | undefined) => (el?.textContent ?? "").replace(/\s+/g, " ").trim();
const short = (s: string) => s.length > 0 && s.length <= 80;

const isOverlay = (el: Element) =>
  el instanceof HTMLElement && el.classList.contains("fixed") && el.classList.contains("inset-0") && !el.classList.contains("pointer-events-none")
  && !el.hasAttribute("aria-hidden") && !el.closest('[role="dialog"],[role="alertdialog"]') && !!el.querySelector(FOCUSABLE);

function hasName(c: HTMLElement) {
  if (c.hasAttribute("aria-label") || c.hasAttribute("aria-labelledby") || c.hasAttribute("title") || c.closest("label")) return true;
  const id = c.id;
  return !!id && !!document.querySelector(`label[for="${CSS.escape(id)}"]`);
}

/** Best on-screen text naming a control, or "" when nothing reasonable exists. */
function nameFor(c: HTMLElement): string {
  const ph = c.getAttribute("placeholder")?.trim();
  if (ph) return ph;
  const cell = c.closest("td,th");
  if (cell instanceof HTMLTableCellElement) {
    const head = cell.closest("table")?.querySelectorAll("thead th, tr:first-child th")[cell.cellIndex];
    if (head && short(textOf(head))) return textOf(head);
  }
  for (let el: HTMLElement | null = c, depth = 0; el && depth < 3; el = el.parentElement, depth++) {
    let sib = el.previousElementSibling;
    while (sib && sib.querySelector(FOCUSABLE)) sib = sib.previousElementSibling;   // skip neighbours that are controls themselves
    const t = textOf(sib);
    if (sib && !sib.matches("input,select,textarea,button") && short(t)) return t;
    if (el.parentElement && el.parentElement.querySelectorAll("input,select,textarea").length > 1) break;   // a row of controls: stop climbing
  }
  return "";
}

const BUDGET = 150;   // controls inspected per slice; the rest waits for the next frame

// globals.css also turns a clipped box that directly holds a table into a horizontal scroller
const SCROLLER = ".overflow-auto,.overflow-x-auto,.overflow-y-auto,.overflow-scroll,.overflow-x-scroll,.overflow-y-scroll,div.overflow-hidden:has(> table),.glass-table";

function focusScroller(el: HTMLElement) {
  if (el.hasAttribute("tabindex") || el.querySelector(FOCUSABLE)) return;
  if (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > el.clientHeight + 1) el.tabIndex = 0;
}

/** Repair one added subtree (the element itself and its descendants). Returns how many nodes it looked at. */
function repair(root: Element): number {
  let n = 0;
  const all = (sel: string) => [...(root.matches(sel) ? [root as HTMLElement] : []), ...root.querySelectorAll<HTMLElement>(sel)];
  all("input,select,textarea").forEach((c) => {
    n++;
    if (SKIP_NAME.has((c as HTMLInputElement).type) || hasName(c)) return;
    const name = nameFor(c);
    if (name) c.setAttribute("aria-label", name);
  });
  all("button:not([aria-label]):not([title])").forEach((b) => {
    n++;
    const t = textOf(b);
    if (!t || !SYMBOL.test(t) || b.querySelector("img[alt]")) return;
    const inDialogHeader = !!b.closest('[role="dialog"]') && /^[×✕✖x]$/i.test(t);
    b.setAttribute("aria-label", inDialogHeader ? tx("Close") : /^[×✕✖✗]$/.test(t) ? tx("Remove") : /^[▲↑]$/.test(t) ? tx("Move up") : /^[▼↓]$/.test(t) ? tx("Move down") : tx("Action"));
  });
  all(".cursor-pointer:not([role]):not([tabindex])").forEach((el) => {
    n++;
    if (/^(A|BUTTON|INPUT|SELECT|TEXTAREA|LABEL|SUMMARY|OPTION|TD|TH|TR)$/.test(el.tagName) || el.querySelector(FOCUSABLE) || el.closest("label,a,button")) return;
    el.setAttribute("role", "button");
    el.tabIndex = 0;
  });
  all(SCROLLER).forEach((el) => { n++; focusScroller(el); });
  const outer = root.parentElement?.closest<HTMLElement>(SCROLLER);   // rows loaded into an existing scroll box
  if (outer) focusScroller(outer);
  return n;
}

const shown = (el: HTMLElement) => {
  if (!el.isConnected || !visible(el)) return false;
  const cs = getComputedStyle(el);
  return cs.visibility !== "hidden" && cs.display !== "none";
};

export function A11yEnhancer() {
  useEffect(() => {
    const openers = new Map<HTMLElement, HTMLElement | null>();
    const dialogs = () => [...openers.keys()].filter((d) => d.isConnected);

    const enhance = (el: HTMLElement) => {
      if (openers.has(el)) return;
      openers.set(el, document.activeElement instanceof HTMLElement ? document.activeElement : null);
      el.setAttribute("role", "dialog");
      el.setAttribute("aria-modal", "true");
      if (!el.hasAttribute("aria-label") && !el.hasAttribute("aria-labelledby")) {
        const h = el.querySelector<HTMLElement>("h1,h2,h3,[role=heading]");
        if (h) { h.id ||= `dlg-${Math.random().toString(36).slice(2, 8)}`; el.setAttribute("aria-labelledby", h.id); }
        else el.setAttribute("aria-label", tx("Dialog"));
      }
      if (!el.contains(document.activeElement)) {
        el.tabIndex = -1;
        (el.querySelector<HTMLElement>("[autofocus]") ?? el).focus({ preventScroll: true });
      }
    };

    const scan = () => {
      document.querySelectorAll("div.fixed.inset-0").forEach((el) => { if (isOverlay(el)) enhance(el as HTMLElement); });
      for (const [el, prev] of openers) {
        if (el.isConnected) continue;
        openers.delete(el);
        if (prev?.isConnected && !dialogs().length) prev.focus({ preventScroll: true });
      }
    };

    // Added subtrees waiting for repair; handled in slices so a large table cannot block a frame.
    const queue = new Set<Element>();
    let raf = 0;
    const drain = () => {
      raf = 0;
      let used = 0;
      for (const el of queue) {
        queue.delete(el);
        if (el.isConnected) used += repair(el);
        if (used >= BUDGET) break;
      }
      if (queue.size) raf = requestAnimationFrame(drain);
    };

    let timer = 0;
    const mo = new MutationObserver((records) => {
      for (const r of records) r.addedNodes.forEach((n) => { if (n instanceof Element) queue.add(n); });
      window.clearTimeout(timer);
      timer = window.setTimeout(() => { scan(); if (queue.size && !raf) raf = requestAnimationFrame(drain); }, 120);
    });
    mo.observe(document.body, { childList: true, subtree: true });

    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if ((e.key === "Enter" || e.key === " ") && t?.getAttribute?.("role") === "button" && t.tagName !== "BUTTON" && t.classList.contains("cursor-pointer")) {
        e.preventDefault();
        t.click();
        return;
      }
      const top = dialogs().filter(shown).pop();   // only a visible, top-most overlay may trap focus or react to Escape
      if (!top) return;
      if (e.key === "Escape") {
        // the dialog's own dismiss control only: [data-dismiss], or a button labelled exactly Close/Dismiss/x (never "Cancel <record>")
        const btn = [...top.querySelectorAll<HTMLElement>("[data-dismiss],button")].find((b) => shown(b) && b.closest('[role="dialog"]') === top
          && (b.hasAttribute("data-dismiss") || CLOSE.test((b.getAttribute("aria-label") ?? b.textContent ?? "").trim())));
        if (btn) { e.stopPropagation(); btn.click(); }
      } else if (e.key === "Tab") {
        const items = [...top.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(shown);
        if (!items.length) return;   // nothing to trap: let the browser move focus
        const first = items[0], last = items[items.length - 1];
        if (!top.contains(document.activeElement) || document.activeElement === top) { e.preventDefault(); (e.shiftKey ? last : first).focus(); }
        else if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    };
    document.addEventListener("keydown", onKey, true);
    scan();
    queue.add(document.body);
    raf = requestAnimationFrame(drain);
    return () => { mo.disconnect(); window.clearTimeout(timer); cancelAnimationFrame(raf); document.removeEventListener("keydown", onKey, true); };
  }, []);
  return null;
}
