/** Arrange the existing inspection controls without creating duplicate buttons. */
export function inspectionToolbar(workbench, lifetime) {
  const byId = id => workbench.querySelector("#" + id);
  const toolbar = byId("inspection-toolbar");
  const more = byId("more-tools");
  const summary = more.querySelector("summary");
  const popup = byId("more-tools-panel");
  const view = byId("view-tools");
  const measure = byId("measurement-tools");
  const parts = byId("part-tools");
  const output = byId("output-tools");
  const condensed = matchMedia("(max-width: 1180px)");
  const origins = new Map();
  const hints = new Map();
  let enabled = false;

  for (const id of ["focus", "hide", "restore"]) {
    const wrapper = document.createElement("span");
    wrapper.className = "tool-hint";
    hints.set(id, wrapper);
  }

  function move(id, group) {
    const node = byId(id);
    const anchor = document.createComment(id);
    node.before(anchor);
    origins.set(node, anchor);
    const wrapper = hints.get(id);
    if (wrapper) {
      group.append(wrapper);
      wrapper.append(node);
    } else {
      group.append(node);
    }
  }

  function reflow() {
    if (!enabled) return;
    more.open = false;
    more.hidden = !condensed.matches;
    if (condensed.matches) popup.append(measure, parts);
    else more.before(measure, parts);
  }

  function close(focus = false) {
    if (!more.open) return;
    more.open = false;
    if (focus) summary.focus();
  }

  condensed.addEventListener("change", reflow, {signal:lifetime});
  document.addEventListener("pointerdown", event => {
    if (!more.contains(event.target)) close();
  }, {signal:lifetime});
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && more.open) close(more.contains(document.activeElement));
  }, {signal:lifetime});
  popup.addEventListener("click", event => {
    if (event.target.closest("#browse-parts, #measure, #section-toggle")) close(true);
  }, {signal:lifetime});

  return {
    setCompact(compact) {
      if (compact === enabled) return;
      enabled = compact;
      toolbar.hidden = !compact;
      workbench.toggleAttribute("data-compact-toolbar", compact);
      if (compact) {
        for (const [group, ids] of [
          [view, ["view", "bookmarks-toggle", "reset", "full-screen", "render-quality", "surface-mode"]],
          [measure, ["measure", "section-toggle"]],
          [parts, ["browse-parts", "focus", "hide", "restore"]],
          [output, ["export-inspection", "copilot-inspection"]],
          [workbench.querySelector("footer"), ["model-status"]],
        ]) for (const id of ids) move(id, group);
        reflow();
      } else {
        close();
        for (const [node, anchor] of origins) anchor.replaceWith(node);
        origins.clear();
        for (const wrapper of hints.values()) wrapper.remove();
      }
    },
    describePartActions(selected) {
      const selectFirst = "请先在零件清单或模型中选中零件";
      for (const [id, wrapper] of hints) {
        const button = byId(id);
        const hint = !selected ? selectFirst : id === "restore" ? "当前没有隐藏零件" : "请选择可操作的可见零件";
        if (button.disabled) {
          wrapper.title = hint;
          wrapper.tabIndex = 0;
          wrapper.setAttribute("aria-label", button.textContent + "，" + hint);
        } else {
          wrapper.removeAttribute("title");
          wrapper.removeAttribute("tabindex");
          wrapper.removeAttribute("aria-label");
        }
      }
    },
  };
}
