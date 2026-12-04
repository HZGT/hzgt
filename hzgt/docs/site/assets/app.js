
(function () {
  "use strict";

  var body = document.body;
  var toggle = document.getElementById("nav-toggle");
  var backdrop = document.getElementById("sidebar-backdrop");
  var sidebar = document.getElementById("sidebar");
  var filterInput = document.getElementById("nav-filter");

  function setNav(open) {
    body.classList.toggle("nav-open", open);
    if (toggle) toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  if (toggle) {
    toggle.addEventListener("click", function () {
      setNav(!body.classList.contains("nav-open"));
    });
  }
  if (backdrop) {
    backdrop.addEventListener("click", function () {
      setNav(false);
    });
  }
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") setNav(false);
    var target = event.target;
    var typing =
      target &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable);
    if (event.key === "/" && !typing && filterInput) {
      event.preventDefault();
      filterInput.focus();
    }
  });
  window.addEventListener("resize", function () {
    if (window.innerWidth > 980) setNav(false);
  });

  // 侧边栏筛选
  if (filterInput && sidebar) {
    var links = Array.prototype.slice.call(sidebar.querySelectorAll(".nav-link"));
    var dirs = Array.prototype.slice.call(sidebar.querySelectorAll(".nav-dir"));
    var groups = Array.prototype.slice.call(sidebar.querySelectorAll(".nav-group"));

    var applyFilter = function () {
      var query = filterInput.value.trim().toLowerCase();
      links.forEach(function (link) {
        var item = link.closest("li");
        var text = (
          link.textContent + " " + (link.getAttribute("title") || "")
        ).toLowerCase();
        item.classList.toggle("nav-hidden", !!query && text.indexOf(query) === -1);
      });
      dirs.reverse().forEach(function (dir) {
        var any = Array.prototype.slice
          .call(dir.querySelectorAll(".nav-link"))
          .some(function (link) {
            return !link.closest("li").classList.contains("nav-hidden");
          });
        dir.classList.toggle("nav-hidden", !!query && !any);
      });
      groups.forEach(function (group) {
        var any = Array.prototype.slice
          .call(group.querySelectorAll(".nav-link"))
          .some(function (link) {
            return !link.closest("li").classList.contains("nav-hidden");
          });
        group.classList.toggle("nav-hidden", !!query && !any);
      });
    };
    filterInput.addEventListener("input", applyFilter);
  }

  // 代码复制
  function fallbackCopy(text) {
    var area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    var ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (error) {
      ok = false;
    }
    document.body.removeChild(area);
    return ok;
  }

  Array.prototype.slice.call(document.querySelectorAll(".copy-btn")).forEach(function (button) {
    button.addEventListener("click", function () {
      var card = button.closest(".code-card");
      var code = card ? card.querySelector("code") : null;
      if (!code) return;
      var text = code.innerText;
      var done = function (ok) {
        var old = button.textContent;
        button.textContent = ok ? "已复制" : "复制失败";
        button.classList.toggle("copied", ok);
        window.setTimeout(function () {
          button.textContent = old;
          button.classList.remove("copied");
        }, 1500);
      };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(
          function () { done(true); },
          function () { done(fallbackCopy(text)); }
        );
      } else {
        done(fallbackCopy(text));
      }
    });
  });

  // 右侧目录高亮
  var tocLinks = Array.prototype.slice.call(document.querySelectorAll(".toc-link"));
  if (tocLinks.length) {
    var targets = tocLinks
      .map(function (link) {
        var raw = link.getAttribute("href") || "";
        if (raw.charAt(0) !== "#") return null;
        try {
          return document.getElementById(decodeURIComponent(raw.slice(1)));
        } catch (error) {
          return null;
        }
      })
      .filter(Boolean);

    var updateToc = function () {
      if (!targets.length) return;
      var current = targets[0];
      var threshold = 140;
      targets.forEach(function (heading) {
        if (heading.getBoundingClientRect().top <= threshold) current = heading;
      });
      if (
        window.innerHeight + window.scrollY >=
        document.documentElement.scrollHeight - 4
      ) {
        current = targets[targets.length - 1];
      }
      tocLinks.forEach(function (link) {
        var raw = (link.getAttribute("href") || "").slice(1);
        link.classList.toggle("active", raw === current.id);
      });
    };

    var ticking = false;
    window.addEventListener(
      "scroll",
      function () {
        if (ticking) return;
        ticking = true;
        window.requestAnimationFrame(function () {
          updateToc();
          ticking = false;
        });
      },
      { passive: true }
    );
    updateToc();
  }
})();
