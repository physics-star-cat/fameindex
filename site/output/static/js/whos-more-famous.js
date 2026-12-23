/* Who's More Famous? Guessing game and two-person comparison.
   Reads the scores embedded in the page; makes no network requests. */
(function () {
    "use strict";
    var data = JSON.parse(document.getElementById("fame-data").textContent);
    var people = data.people;
    var bySlug = {};
    people.forEach(function (p) { bySlug[p.slug] = p; });
    function $(id) { return document.getElementById(id); }
    function el(tag, text, cls) {
        var e = document.createElement(tag);
        if (text !== undefined) e.textContent = text;
        if (cls) e.className = cls;
        return e;
    }

    /* --- Game --- */
    var MIN_GAP = 2; // closer than this is a coin toss, not a question
    var pair = [], streak = 0, best = 0, answered = false;
    try { best = parseInt(localStorage.getItem("mf-best"), 10) || 0; } catch (e) { /* private mode */ }

    function pickPair() {
        var a, b, tries = 0;
        do {
            a = people[Math.floor(Math.random() * people.length)];
            b = people[Math.floor(Math.random() * people.length)];
            tries++;
        } while (tries < 500 && (a === b || Math.abs(a.score - b.score) < MIN_GAP ||
                 (pair.length && (pair.indexOf(a) > -1 || pair.indexOf(b) > -1))));
        return [a, b];
    }
    function drawCard(i, revealed) {
        var card = $("card-" + i), p = pair[i];
        card.textContent = "";
        card.className = "mf-card";
        card.disabled = revealed;
        card.appendChild(el("span", p.name, "mf-name"));
        card.appendChild(el("span", revealed ? p.score.toFixed(1) + "  #" + p.rank : p.category, "mf-detail"));
        if (revealed) card.classList.add(p.score > pair[1 - i].score ? "win" : "lose");
    }
    function newRound() {
        pair = pickPair();
        answered = false;
        drawCard(0, false);
        drawCard(1, false);
        $("game-prompt").textContent = "Who's more famous? Tap your answer.";
        $("next").hidden = true;
    }
    function answer(i) {
        if (answered) return;
        answered = true;
        var right = pair[i].score > pair[1 - i].score;
        var winner = pair[0].score > pair[1].score ? pair[0] : pair[1];
        streak = right ? streak + 1 : 0;
        if (streak > best) {
            best = streak;
            try { localStorage.setItem("mf-best", String(best)); } catch (e) { /* private mode */ }
        }
        drawCard(0, true);
        drawCard(1, true);
        $("game-prompt").textContent = (right ? "Correct. " : "Wrong. ") + winner.name + " was more famous in " + data.month + ".";
        $("streak").textContent = streak;
        $("best").textContent = best;
        $("next").hidden = false;
        $("next").focus({ preventScroll: true });
    }
    $("card-0").addEventListener("click", function () { answer(0); });
    $("card-1").addEventListener("click", function () { answer(1); });
    $("next").addEventListener("click", newRound);
    $("best").textContent = best;
    if (people.length > 3) {
        newRound();
        $("game").hidden = false;
    }

    /* --- Compare --- */
    var pickA = $("pick-a"), pickB = $("pick-b");
    people.slice().sort(function (x, y) { return x.name.localeCompare(y.name); }).forEach(function (p) {
        [pickA, pickB].forEach(function (s) {
            var o = el("option", p.name);
            o.value = p.slug;
            s.appendChild(o);
        });
    });

    function row(cells, head, winCol) {
        var tr = el("tr");
        cells.forEach(function (c, i) {
            tr.appendChild(el(head || i === 0 ? "th" : "td", c, i === winCol ? "win" : ""));
        });
        return tr;
    }
    function showResult() {
        var a = bySlug[pickA.value], b = bySlug[pickB.value], out = $("compare-result");
        out.textContent = "";
        if (!a || !b) return;
        if (a === b) {
            out.appendChild(el("p", "Pick two different people."));
            return;
        }
        var verdict;
        if (a.score === b.score) {
            verdict = a.name + " and " + b.name + " were level in " + data.month + ".";
        } else {
            var w = a.score > b.score ? a : b, l = w === a ? b : a;
            verdict = w.name + " was more famous than " + l.name + " in " + data.month + ".";
        }
        out.appendChild(el("p", verdict, "mf-verdict"));

        var table = el("table"), body = el("tbody"), aLeads = 0, bLeads = 0, both = 0;
        var head = el("thead");
        head.appendChild(row(["", a.name, b.name], true));
        table.appendChild(head);
        body.appendChild(row(["RANK", "#" + a.rank, "#" + b.rank], false, a.score === b.score ? -1 : a.score > b.score ? 1 : 2));
        data.months.forEach(function (m, i) {
            var x = a.history[i], y = b.history[i];
            var win = -1;
            if (x !== null && y !== null) {
                both++;
                if (x > y) { aLeads++; win = 1; } else if (y > x) { bLeads++; win = 2; }
            }
            body.appendChild(row([m, x === null ? "-" : x.toFixed(1), y === null ? "-" : y.toFixed(1)], false, win));
        });
        table.appendChild(body);
        if (both > 1) {
            var lead = aLeads === bLeads ? "They have led " + aLeads + " months each."
                : (aLeads > bLeads ? a.name : b.name) + " had the higher score in " + Math.max(aLeads, bLeads) +
                  " of the last " + both + " months.";
            out.appendChild(el("p", lead));
        }
        out.appendChild(table);
    }
    // The pair lives in the #fragment so a comparison can be linked to without
    // creating thousands of near-identical URLs for search engines to crawl.
    function readHash() {
        var parts = decodeURIComponent(location.hash.slice(1)).split("-v-");
        var a = bySlug[parts[0]];
        if (!a) return false;
        var b = bySlug[parts[1]];
        if (!b) b = people[0] === a ? people[1] : people[0];
        pickA.value = a.slug;
        pickB.value = b.slug;
        showResult();
        $("compare").scrollIntoView();
        return true;
    }
    function onPick() {
        showResult();
        history.replaceState(null, "", "#" + pickA.value + "-v-" + pickB.value);
    }
    pickA.addEventListener("change", onPick);
    pickB.addEventListener("change", onPick);
    window.addEventListener("hashchange", readHash);
    $("compare-form").hidden = false;
    if (!readHash()) {
        pickA.value = (bySlug["cristiano-ronaldo"] || people[0]).slug;
        pickB.value = (bySlug["lionel-messi"] || people[1]).slug;
        showResult();
    }
})();
