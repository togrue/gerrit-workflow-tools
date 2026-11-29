// "Review chains": the rows of src/chainRows.ts drawn as a tree. A chain row is its top change's
// number, the chain progress bar and its detail; a click on it opens the top change, the chevron
// opens or closes it. Each change wears a dot in the colour of where it stands. Selection and arrow-key walking
// are common.js's rowSelection (one row at a time); here are opening and closing rows (a click on
// a section or a chain, Left and Right), type-to-find, the buttons on a row, and the context object
// each row hands to VS Code's context menu (`webview/context` in package.json). While ger is not
// running, the page says why and offers the next step instead.

(function () {
  const { h, icon, post, listen, rowSelection } = window.ger;
  const root = document.getElementById("root");

  let vm = { rows: [] };
  let list = null;
  /** Rows opened or closed here that the extension has not sent back yet, by key. */
  const toggled = new Map();

  const isOpen = (row) => Boolean(row.children) && (toggled.has(row.key) ? toggled.get(row.key) : row.open);

  /** The rows on screen, depth first, each with its depth and the row it is under. */
  function visible() {
    const out = [];
    const walk = (rows, depth, parent) => {
      for (const row of rows) {
        out.push({ row, depth, parent });
        if (isOpen(row)) {
          walk(row.children, depth + 1, row);
        }
      }
    };
    walk(vm.rows, 0, null);
    return out;
  }

  /** Every row, closed ones too: which badge columns there are does not change as rows open. */
  function all(rows = vm.rows) {
    return rows.flatMap((row) => [row, ...all(row.children || [])]);
  }

  const selection = rowSelection({
    rows: () => visible().map((entry) => entry.row),
    multiple: false,
    role: "treeitem",
    // A change shows in the Change view as you walk to it, and so does a chain's top change; a section opens on Enter, the headline runs.
    open: (row, keepFocus) => {
      if (row.target) {
        post("open", { target: row.target, keepFocus });
      } else if (!keepFocus && row.children) {
        toggle(row);
      } else if (!keepFocus && row.command) {
        post("command", { command: row.command });
      }
    },
    context: (row) =>
      row.context
        ? { ...row.context, preventDefaultContextMenuItems: true, chain: row.target.chain, number: row.target.number }
        : { preventDefaultContextMenuItems: true },
  });

  /** Open or close `row`; the extension remembers it. A click selects the row first, and Left steps out to it first: no selected row is hidden. */
  function toggle(row) {
    const next = !isOpen(row);
    toggled.set(row.key, next);
    post("expand", { key: row.key, open: next });
    draw(vm);
  }

  /** `**bold**` and `` `code` `` drawn so; the rest is text. */
  function rich(text) {
    return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map((part) => {
      if (/^\*\*[^*]+\*\*$/.test(part)) {
        return h("b", {}, part.slice(2, -2));
      }
      return /^`[^`]+`$/.test(part) ? h("code", {}, part.slice(1, -1)) : part;
    });
  }

  /** What is missing and what to do, as VS Code's welcome text of a view: paragraphs, each with its buttons. */
  function welcome(lines) {
    return h(
      "div",
      { class: "welcome" },
      lines.map((line) => [
        h("p", {}, rich(line.text)),
        line.links.map((link) => h("button", { class: "button wide", onclick: () => post("command", { command: link.command, args: link.args }) }, link.label)),
      ]),
    );
  }

  const BADGE_KINDS = ["comments", "review", "ci"];

  function rowElement({ row, depth }, slots) {
    const { classes, ...attributes } = selection.attributes(row);
    const opened = isOpen(row);
    const twist = row.children ? h("span", { class: `twist codicon codicon-chevron-${opened ? "down" : "right"}` }) : h("span", { class: "twist" });
    return h(
      "div",
      {
        class: ["row", `depth-${Math.min(depth, 3)}`, `kind-${row.kind}`, ...classes].filter(Boolean).join(" "),
        ...attributes,
        "aria-level": String(depth + 1),
        "aria-expanded": row.children ? String(opened) : undefined,
        title: row.tooltip || undefined,
      },
      twist,
      // A commit of your stack: its sync icon, as Local stack draws it. Anyone else's change: an empty slot, so subjects line up.
      row.syncIcon
        ? h("span", { class: `codicon codicon-${row.syncIcon} sync sync-${row.sync}`, title: row.syncTitle })
        : row.icon
          ? icon(row.icon, row.tone)
          : row.target
            ? h("span", { class: "codicon" })
            : null,
      row.mark ? h("span", { class: `mark progress-${row.mark}`, title: row.tooltip.split(" · ")[0] }) : null,
      h("span", { class: "label" }, row.label),
      row.progress
        ? h(
            "span",
            { class: "progress", "aria-hidden": "true" },
            row.progress.flatMap((part) => Array.from({ length: part.cells }, () => h("span", { class: `progress-${part.state}` }))),
          )
        : null,
      row.active ? h("span", { class: "codicon codicon-circle-filled activity", title: "New activity since you last looked" }) : null,
      h("span", { class: "detail" }, row.detail),
      row.actions.length ? h("span", { class: "actions" }, row.actions.map((action) => h("button", { class: `codicon codicon-${action.icon}`, title: action.title, "data-command": action.command }))) : null,
      row.target ? h("span", { class: "badges" }, slots.map((slot) => window.ger.badge(row.badges[slot], BADGE_KINDS[slot]))) : null,
    );
  }

  function draw(next) {
    vm = next;
    // What the extension now says of a row is what it remembered: the page's own note of it can go.
    for (const row of all()) {
      if (toggled.get(row.key) === row.open) {
        toggled.delete(row.key);
      }
    }
    selection.keep();
    const hadFocus = list !== null && document.activeElement === list;
    const scroll = document.scrollingElement ? document.scrollingElement.scrollTop : 0;
    if (vm.welcome) {
      root.replaceChildren(welcome(vm.welcome));
      list = null;
      return;
    }
    const slots = [0, 1, 2].filter((slot) => all().some((row) => row.badges[slot]));
    list = h("div", { class: "list tree", role: "tree", tabindex: "0", "aria-label": "Review chains" }, visible().map((entry) => rowElement(entry, slots)));
    wire(list);
    root.replaceChildren(list);
    if (document.scrollingElement) {
      document.scrollingElement.scrollTop = scroll;
    }
    if (hadFocus) {
      list.focus();
    }
  }

  // --- Type-to-find -----------------------------------------------------------------

  let typed = "";
  let typedTimer;

  /** Walk to the next row on screen whose label starts with what was typed, from the focused one on. */
  function find(char) {
    clearTimeout(typedTimer);
    typedTimer = setTimeout(() => (typed = ""), 800);
    typed += char.toLowerCase();
    const rows = visible().map((entry) => entry.row);
    const at = Math.max(0, rows.findIndex((row) => row.key === selection.focused()));
    // A new letter looks from the next row on; more letters of the same word may stay on this one.
    const start = typed.length === 1 ? at + 1 : at;
    const order = [...rows.slice(start), ...rows.slice(0, start)];
    const hit = order.find((row) => row.label.toLowerCase().startsWith(typed));
    if (hit) {
      selection.go(hit.key);
    }
  }

  function wire(element) {
    selection.wire(element);
    element.addEventListener("click", (event) => {
      const rowElement = event.target.closest(".row");
      if (!rowElement) {
        return;
      }
      const row = selection.rowOf(rowElement.dataset.key);
      const button = event.target.closest("button");
      if (button) {
        post("command", { command: button.dataset.command, args: [{ chain: row.target.chain, number: row.target.number }] });
      } else if (row.children && (!row.target || event.target.closest(".twist"))) {
        // A section opens and closes anywhere; a chain by its chevron, as the rest of it opens its top change.
        toggle(row);
      } else if (row.command && !(event.detail > 1)) {
        post("command", { command: row.command });
      }
    });
    element.addEventListener("keydown", (event) => {
      const entries = visible();
      const entry = entries.find((e) => e.row.key === selection.focused());
      if (event.ctrlKey || event.metaKey || event.altKey) {
        return;
      }
      if (event.key === "ArrowRight" && entry && entry.row.children) {
        if (isOpen(entry.row)) {
          selection.go(entry.row.children[0].key);
        } else {
          toggle(entry.row);
        }
      } else if (event.key === "ArrowLeft" && entry) {
        if (isOpen(entry.row)) {
          toggle(entry.row);
        } else if (entry.parent) {
          selection.go(entry.parent.key);
        }
      } else if (event.key && event.key.length === 1 && event.key !== " ") {
        find(event.key);
      } else {
        return;
      }
      event.preventDefault();
    });
  }

  document.body.setAttribute("data-vscode-context", JSON.stringify({ preventDefaultContextMenuItems: true }));
  listen(draw);
})();
