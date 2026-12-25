"""Driver add-on for tools/check_in_anki.py. NOT part of the shipped add-on.

Runs inside a throwaway Anki (see sandbox.py) and checks, against the real thing, what unit tests cannot: the shared
stylesheet, bulk colouring with undo, the editor, the deck scope and what the reviewer actually shows. Results go to
$COLORCODING_SHOTS_LOG as PASS/FAIL lines; every wait is bounded (see driver_kit.py).
"""
import importlib
import json
import os
import threading
import types

from aqt import dialogs, mw
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractItemView, QApplication, QDialog, QMenu, QMessageBox, QPushButton

from . import driver_kit as kit

# What an editor field holds / how its coloured spans look to the browser engine.
FIELDS_JS = ("(function(){var out=[];document.querySelectorAll('*').forEach(function(e){if(e.shadowRoot){"
             "var ed=e.shadowRoot.querySelector('anki-editable');if(ed)out.push(ed.innerHTML);}});return out;})()")
EDITOR_SPANS_JS = ("(function(){var out=[];document.querySelectorAll('*').forEach(function(e){if(e.shadowRoot){"
                   "e.shadowRoot.querySelectorAll('.ColorCoding').forEach(function(s){var c=getComputedStyle(s);"
                   "out.push([s.dataset.group,c.color,c.fontWeight]);});}});return out;})()")
REVIEWER_SPANS_JS = ("(function(){var out=[];document.querySelectorAll('.ColorCoding').forEach(function(s){"
                     "var c=getComputedStyle(s);out.push([s.dataset.group,c.color,c.fontWeight]);});return out;})()")
# Smart case in the editor script itself: colorizeWords on detached elements, the same cases tests/test_colorize.py
# runs through the Python matcher. Each run gives "text>group" for every coloured word.
SMART_CASE_JS = """(function(){
    function run(entries, text) {
        var box = document.createElement('div');
        box.textContent = text;
        colorizeWords(box, buildWordMap(entries));
        return Array.from(box.querySelectorAll('.ColorCoding')).map(function(s){ return s.textContent + '>' + s.dataset.group; });
    }
    return [
        run([{word: 'from', group: 'SQL'}], 'from From FROM fRoM'),
        run([{word: 'FROM', group: 'SQL'}], 'from From FROM fRoM'),
        run([{word: 'us', group: 'Words'}, {word: 'US', group: 'Country'}], 'us US Us'),
        run([{word: 'US', group: 'Country'}, {word: 'us', group: 'Words'}], 'US us'),
        run([{word: 'South Europe', group: 'Places'}, {word: 'europe', group: 'Loose'}], 'South Europe SOUTH EUROPE'),
        run([{word: 'new york', group: 'Places'}, {word: 'York', group: 'Other'}], 'NEW YORK York york'),
        run([{word: 'from', group: 'SQL'}], 'FROMAGE (FROM)'),
    ];
})()"""
SMART_CASE_EXPECTED = [
    ["from>SQL", "From>SQL", "FROM>SQL", "fRoM>SQL"],
    ["FROM>SQL"],
    ["us>Words", "US>Country", "Us>Words"],
    ["US>Country", "us>Words"],
    ["South Europe>Places", "EUROPE>Loose"],
    ["NEW YORK>Places", "York>Other"],
    ["FROM>SQL"],
]
# A phrase across the whitespace HTML collapses: a newline plus an indent, a non-breaking space, a double space. Each run
# gives the coloured span's "text|data-name>group" (the text is kept as written, the name is squashed).
PHRASE_JS = """(function(){
    function run(entries, text) {
        var box = document.createElement('div');
        box.textContent = text;
        colorizeWords(box, buildWordMap(entries));
        return Array.from(box.querySelectorAll('.ColorCoding')).map(function(s){
            return s.textContent + '|' + s.dataset.name + '>' + s.dataset.group; });
    }
    return [
        run([{word: 'output token', group: 'Object'}], 'the first output\\n  token, Output\\u00a0Token'),
        run([{word: 'Vindolanda and\\u00a0Housteads', group: 'Landmark'}], 'Vindolanda and Housteads'),
        run([{word: 'output token', group: 'Object'}], 'outputtoken'),
        run([{word: ' \\u00a0', group: 'Object'}], 'a  b'),
    ];
})()"""
PHRASE_EXPECTED = [
    ["output\n  token|output token>Object", "Output\u00a0Token|Output Token>Object"],
    ["Vindolanda and Housteads|Vindolanda and Housteads>Landmark"],
    [],
    [],
]
# The two matchers (colorize.py and the editor script) must give the same HTML for the same stored text. Every sample goes
# through both and the results are compared: cloze syntax and hints, MathJax, [sound:]/[anki:]/[latex]/[$] and style/comment
# contents stay untouched; the words around them are coloured. The words are in the protected text too, to prove it.
PARITY_GROUPS = {"Places": {"color": "#798aff", "bold": False}, "People": {"color": "#ff44a1", "bold": True},
                 "Code": {"color": "#3ad459", "bold": False}}
PARITY_ENTRIES = [{"word": word, "group": group} for word, group in (
    ("paris", "Places"), ("Ada Lovelace", "People"), ("async", "Code"), ("std::vector", "Code"), ("hint", "Code"),
    ("sound", "Code"), ("anki", "Code"), ("latex", "Code"))]
PARITY_SAMPLES = [
    "{{c1::paris::which paris}} and {{c2::async}}",
    "{{c1::produces {{c2::the first Ada\n  Lovelace}}}} async",
    "{{C1::paris}} {{c1::paris::HINT hint}} and a hint outside",
    "{{c1::std::vector::hint async}} std::vector async",
    "<b>{{c1::paris</b>::hint paris}} paris",
    "\\(paris + async\\) paris \\[ async \\] async",
    "[sound:paris.mp3] paris [anki:play:q:0] async",
    "[latex]paris[/latex] paris [$]async[/$] async [$$]paris[/$$] async",
    "<style>.paris { color: red }</style>paris <!-- paris -->async",
    "paris, Paris and PARIS; asyncawait is plain",
]
PARITY_JS = """(function(entries, samples){
    return samples.map(function(sample){
        var box = document.createElement('div');
        box.innerHTML = sample;
        colorizeWords(box, buildWordMap(entries));
        return box.innerHTML;
    });
})(%s, %s)"""
# Focus the first field and select a word in it, the way a person does before "Set color group". Gives the selection.
SELECT_WORD_JS = """(function(word){
    var found = null;
    document.querySelectorAll('*').forEach(function(e){ if (!found && e.shadowRoot) {
        var ed = e.shadowRoot.querySelector('anki-editable'); if (ed) found = ed; } });
    found.focus();
    var walker = document.createTreeWalker(found, NodeFilter.SHOW_TEXT), node;
    while ((node = walker.nextNode())) {
        var at = node.textContent.indexOf(word);
        if (at >= 0) {
            window.getSelection().setBaseAndExtent(node, at, node, at + word.length);
            return window.getSelection().toString();
        }
    }
    return null;
})("%s")"""
# The editor toolbar's buttons that carry a command, as [command, shown]: shown = it has a size, is not hidden and lies
# inside the page. The add-on's C and G buttons are the commands "foo" and "colorcoding_setgroup".
TOOLBAR_JS = """(function(){
    var out = [];
    document.querySelectorAll('button[data-command]').forEach(function(b){
        var r = b.getBoundingClientRect(), s = getComputedStyle(b);
        out.push([b.getAttribute('data-command'),
                  r.width > 0 && s.display !== 'none' && s.visibility !== 'hidden' && r.left >= 0 && r.right <= window.innerWidth]);
    });
    return out;
})()"""
FIELDS_READY_JS =("(function(){var n=0;document.querySelectorAll('*').forEach(function(e){if(e.shadowRoot){"
                   "var ed=e.shadowRoot.querySelector('anki-editable');if(ed)n++;}});return n>=2;})()")


def scenario():
    addon = os.environ.get("COLORCODING_ADDON", "colorcoding_groups")
    cc = importlib.import_module(addon)
    colorize = importlib.import_module(addon + ".colorize")
    col = mw.col
    tips = []
    cc.tooltip = lambda message, *args, **kwargs: tips.append(message)
    cc.askUser = lambda *args, **kwargs: True  # the bulk-colouring question
    real_ask_to_send = cc.askToSend  # the real confirmation box, for the one step that presses its buttons
    cc.askToSend = lambda *args, **kwargs: (True, False)  # the send confirmation: agrees, without "Don't ask again"
    import aqt.operations
    aqt.operations.show_exception = lambda *args, **kwargs: (  # a failed operation would pop up a dialog
        kit.log("OPERATION ERROR: " + repr(kwargs.get("exception"))), tips.append("error"))
    config = cc.read_config()
    matcher = colorize.make_matcher(config)
    paint = lambda text: colorize.colorize_html(text, matcher)  # noqa: E731
    css_path = os.path.join(col.media.dir(), colorize.CSS_FILENAME)
    rgb = {"Places": "rgb(121, 138, 255)", "People": "rgb(255, 68, 161)", "Dates": "rgb(255, 203, 118)",
           "Code": "rgb(58, 212, 89)"}
    check = kit.check

    # --- the shared stylesheet ---------------------------------------------------------------------------
    kit.step("stylesheet at profile open")
    with open(css_path, encoding="utf-8") as file:
        check("stylesheet written when the profile opens", file.read() == colorize.build_css(config["groups"]))

    # --- demo notes ----------------------------------------------------------------------------------------
    kit.step("demo notes")
    basic = col.models.by_name("Basic")
    check("note type starts without the @import", not colorize.has_import(basic["css"]))
    demo, sub, other = col.decks.id("Demo"), col.decks.id("Demo::Sub"), col.decks.id("Other")

    def add(front, deck):
        note = col.new_note(basic)
        note["Front"], note["Back"] = front, ""
        col.add_note(note, deck)
        return note.id

    legacy = ('<span style="color: #798aff; font-weight: normal;" class="ColorCoding" data-name="Paris" '
              'data-group="Places">Paris</span> in 1843')
    n1 = add("Paris and async, but not asynchronous", demo)
    n2 = add(legacy, sub)
    n3 = add("Paris", other)
    n4 = add("{{c1::Ada Lovelace::person}} wrote in Paris \\(Paris\\)", demo)
    front = lambda nid: col.get_note(nid)["Front"]  # noqa: E731
    original = {nid: front(nid) for nid in (n1, n2, n3, n4)}

    def bulk(remove):
        tips.clear()
        cc.bulk_for_deck(demo, remove=remove)
        return kit.wait(lambda: tips, f"the bulk {'removal' if remove else 'colouring'} of the Demo deck to finish", 20000)

    # --- bulk: colour a deck and its subdecks, undo, redo, remove ------------------------------------------
    kit.step("bulk colouring")
    yield bulk(False)
    check("bulk: reports 3 of 3 notes", "Colored 3 of 3 notes" in tips[-1], tips)
    for nid in (n1, n2, n4):
        check(f"bulk: note {nid} equals the Python output", front(nid) == paint(original[nid]), front(nid))
    check("bulk: the old inline style is gone", "style=" not in front(n2), front(n2))
    check("bulk: cloze syntax and MathJax left alone",
          front(n4).startswith("{{c1::<span") and "::person}}" in front(n4) and "\\(Paris\\)" in front(n4), front(n4))
    check("bulk: a note outside the deck is untouched", front(n3) == "Paris", front(n3))
    check("bulk: the note type now imports the stylesheet", colorize.has_import(col.models.get(basic["id"])["css"]))
    check("bulk: one undo step named Color Coding", col.undo_status().undo == "Color Coding", col.undo_status().undo)

    kit.step("undo and redo")
    col.undo()
    check("undo restores every note", all(front(nid) == original[nid] for nid in original))
    kit.log("info  note type still imports after undo: " + str(colorize.has_import(col.models.get(basic["id"])["css"])))
    col.redo()
    check("redo colours them again", front(n1) == paint(original[n1]))

    kit.step("bulk removal")
    yield bulk(True)
    check("remove: no spans left", all("ColorCoding" not in front(nid) for nid in (n1, n2, n4)))
    check("remove: the words themselves are kept", front(n1) == original[n1] and front(n2) == "Paris in 1843")
    yield bulk(False)
    check("colouring again after removing works", front(n1) == paint(original[n1]))

    # --- menus ---------------------------------------------------------------------------------------------
    kit.step("menus")

    def open_browser():
        """The Browser with Anki's legacy editor, whatever key is down (kit.legacy_editor); fails the run if it is not."""
        with kit.legacy_editor():
            window = dialogs.open("Browser", mw)
        editor_class = type(window.editor).__name__
        check("the Browser opened with the legacy editor, not NewEditor (Shift down or the experiment on)",
              editor_class == "Editor", editor_class)
        return window

    menu = QMenu()
    cc.on_deck_options_menu(menu, demo)
    texts = [action.text() for action in menu.actions()]
    check("deck options menu has both entries", sum("Color Coding" in text for text in texts) == 2, texts)
    browser = open_browser()
    yield kit.wait(lambda: kit.exposed(browser), "the Browser to appear on screen")
    texts = [action.text() for action in browser.form.menu_Notes.actions()]
    check("browser Notes menu has both entries", sum("Color Coding" in text for text in texts) == 2, texts)
    browser.close()

    # --- the C and G buttons are in the editor's toolbar of every window that has an editor -------------------
    kit.step("editor toolbar")

    def toolbar(label, editor):
        buttons = kit.js_value(editor.web, TOOLBAR_JS, f"{label}'s toolbar to be read")
        yield buttons
        shown = dict(buttons.value)
        for command, name in (("foo", "C"), ("colorcoding_setgroup", "G")):
            check(f"toolbar: the {name} button is in the {label}'s toolbar and visible", shown.get(command) is True,
                  buttons.value)

    def gone(window):
        try:
            return not window.isVisible()
        except RuntimeError:  # Anki deletes a closed window's Qt object
            return True

    def click_in_window(widget):
        """Click `widget` the way the window system would, so Qt may discard it if a modal window blocks its window.
        QTest.mouseClick(widget) hands the event straight to the widget and never meets that blocking (a control run
        showed it reaching even an unrelated window under a modal one)."""
        window = widget.window()
        QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         widget.mapTo(window, widget.rect().center()))

    add_window = dialogs.open("AddCards", mw)
    yield kit.wait(lambda: kit.exposed(add_window), "the Add window to appear on screen")
    yield kit.js_until(add_window.editor.web, FIELDS_READY_JS, "the Add window's fields to render", 20000)
    yield from toolbar("Add window", add_window.editor)
    add_window.close()
    yield kit.wait(lambda: gone(add_window), "the Add window to close")

    browser = open_browser()
    yield kit.wait(lambda: kit.exposed(browser), "the Browser to appear on screen")
    browser.search_for(f"nid:{n1}")
    yield kit.wait(lambda: browser.editor.note is not None and browser.editor.note.id == n1,
                   "the note to load in the Browser's editor")
    yield kit.js_until(browser.editor.web, FIELDS_READY_JS, "the Browser's fields to render", 20000)
    yield from toolbar("Browser", browser.editor)
    browser.close()
    yield kit.wait(lambda: gone(browser), "the Browser to close")

    col.decks.select(demo)
    mw.moveToState("review")
    yield kit.wait(lambda: mw.state == "review" and mw.reviewer.card is not None, "the reviewer to show a card", 20000)
    with kit.legacy_editor():
        mw.onEditCurrent()
    yield kit.wait(lambda: any(type(w).__name__ == "EditCurrent" and kit.exposed(w) for w in QApplication.topLevelWidgets()),
                   "Edit Current to appear on screen")
    edit_current = next(w for w in QApplication.topLevelWidgets() if type(w).__name__ == "EditCurrent" and kit.exposed(w))
    editor_class = type(edit_current.editor).__name__
    check("Edit Current opened with the legacy editor, not NewEditor (Shift down or the experiment on)",
          editor_class == "Editor", editor_class)
    yield kit.js_until(edit_current.editor.web, FIELDS_READY_JS, "Edit Current's fields to render", 20000)
    yield from toolbar("Edit Current window", edit_current.editor)
    edit_current.close()
    yield kit.wait(lambda: gone(edit_current), "Edit Current to close")
    mw.moveToState("deckBrowser")

    # --- Tools > Add-ons > Config opens the add-on's settings window ------------------------------------------
    kit.step("Config button")
    check("config: the add-on registered a Config action with Anki", mw.addonManager.configAction(cc.__name__) is not None)
    # Anki's Add-ons window is modal, and the settings window opened from it is modal over it on purpose
    kit.expected_modals.update(("AddonsDialog", "ComplexWindow4"))
    addons_dialog = dialogs.open("AddonsDialog", mw.addonManager)
    yield kit.wait(lambda: kit.exposed(addons_dialog), "the Add-ons window to appear on screen")
    row = next((i for i, meta in enumerate(addons_dialog.addons) if meta.dir_name == cc.__name__), None)  # rows follow .addons
    check("config: the add-on is listed in the Add-ons window", row is not None, cc.__name__)
    config_button = next((b for b in addons_dialog.findChildren(QPushButton) if b.text().replace("&", "") == "Config"), None)
    check("config: the Add-ons window has a Config button", config_button is not None,
          [b.text() for b in addons_dialog.findChildren(QPushButton)])
    if row is not None and config_button is not None:
        addons_dialog.form.addonList.setCurrentRow(row)
        check("config: the Config button is enabled for the add-on", config_button.isEnabled())
        config_button.click()  # what a person does: select the add-on, press Config
        yield kit.wait(lambda: getattr(mw, "myWidget", None) is not None and mw.myWidget.isVisible()
                       and kit.exposed(mw.myWidget), "the settings window to open from the Config button")
        check("config: the Config button opened the add-on's settings window", type(mw.myWidget).__name__ == "ComplexWindow4")
        # Qt discards input to a window the modal Add-ons window blocks, so every window reachable from here must be
        # in its chain of parents. A discarded click leaves the window as it was: nothing to wait for, only to look at.
        settings_window = mw.myWidget
        # The window opens on the groups, with the word list one tab over.
        check("config: the settings window opens on the Groups tab",
              settings_window.tabs.currentWidget() is settings_window.groups_view
              and settings_window.tabs.tabText(0) == "Groups" and settings_window.tabs.tabText(1) == "Words",
              [settings_window.tabs.tabText(i) for i in range(settings_window.tabs.count())])
        groups_table = settings_window.groups_view.table
        shown_groups = [groups_table.item(row, 0).text() for row in range(groups_table.rowCount())]
        check("config: the Groups tab lists every group of the vocabulary",
              shown_groups == sorted(cc.read_config()["groups"], key=str.lower) and len(shown_groups) > 1, shown_groups)
        # A group's Edit shows the words inside it. The dialog is modal and blocks the click that opens it, so a timer
        # inside its event loop reads it and presses Cancel the way a person would (a click the Add-ons window's modality
        # discards leaves the dialog open: it is then closed by hand and the check fails).
        edited_group = shown_groups[shown_groups.index("People")] if "People" in shown_groups else shown_groups[0]
        expected_words = sorted((e["word"] for e in cc.read_config()["entries"] if e.get("group") == edited_group),
                                key=str.lower)
        peeked = {}

        def peek_at_group_dialog(tries=0):
            dialog = QApplication.activeModalWidget()
            if (dialog is None or not kit.exposed(dialog)) and tries < 50:
                QTimer.singleShot(100, lambda: peek_at_group_dialog(tries + 1))
                return
            if dialog is not None:
                peeked["type"] = type(dialog).__name__
                peeked["name"] = dialog.name_edit.text()
                if dialog.words_list is not None:
                    peeked["words"] = [dialog.words_list.item(i).text() for i in range(dialog.words_list.count())]
                click_in_window(dialog.btn_cancel)
                peeked["took_input"] = not dialog.isVisible()
                if dialog.isVisible():
                    dialog.reject()
            peeked["done"] = True

        kit.expected_modals.add("GroupPropertiesDialog")
        QTimer.singleShot(100, peek_at_group_dialog)
        click_in_window(groups_table.cellWidget(shown_groups.index(edited_group), 3))  # that group's Edit button
        yield kit.wait(lambda: peeked.get("done"), "the group's Edit dialog to be read")
        kit.expected_modals.discard("GroupPropertiesDialog")
        check("config: a group's Edit opens its dialog, takes input over the Add-ons window and shows the group",
              peeked.get("type") == "GroupPropertiesDialog" and peeked.get("took_input") is True
              and peeked.get("name") == edited_group, peeked)
        check("config: a group's Edit lists the words inside it", bool(expected_words) and peeked.get("words") == expected_words,
              (peeked.get("words"), expected_words))
        # Every edit there is kept at once, like the rest of this window: Add Group (its dialog stood in for) is saved.
        saved_config = cc.read_config()
        real_properties = cc.GroupPropertiesDialog

        class AddsGroup:
            def __init__(self, *args, **kwargs):
                pass

            def exec(self):
                return QDialog.DialogCode.Accepted

            def get_data(self):
                return "Added from the Groups tab", "#abcdef", True

        cc.GroupPropertiesDialog = AddsGroup
        settings_window.groups_view.add_group()
        cc.GroupPropertiesDialog = real_properties
        check("config: a group added in the Groups tab is saved at once",
              cc.read_config()["groups"].get("Added from the Groups tab") == {"color": "#abcdef", "bold": True},
              cc.read_config()["groups"])
        check("config: ...and is in the window's own data too", "Added from the Groups tab" in settings_window.groups)
        cc.write_config(saved_config)  # leave the vocabulary as the later steps expect it
        settings_window.load_data()
        check("config: reloading shows the vocabulary as it was",
              "Added from the Groups tab" not in [groups_table.item(row, 0).text() for row in range(groups_table.rowCount())])
        click_in_window(settings_window.btnModifyManually)
        yield kit.wait(lambda: getattr(settings_window, "manual_editing", None) is not None
                       and settings_window.manual_editing.isVisible() and kit.exposed(settings_window.manual_editing),
                       "Modify Manually to open from the settings window")
        manual = settings_window.manual_editing
        click_in_window(manual.cancelButton)
        yield 800
        check("config: Modify Manually, opened from the Config-opened window, takes input", gone(manual))
        click_in_window(settings_window.btnSettings)
        yield kit.wait(lambda: getattr(settings_window, "settings_dialog", None) is not None
                       and settings_window.settings_dialog.isVisible() and kit.exposed(settings_window.settings_dialog),
                       "Font Settings to open from the settings window")
        font_settings = settings_window.settings_dialog
        click_in_window(font_settings.btnCancel)
        yield 800
        check("config: Font Settings, opened from the Config-opened window, takes input", gone(font_settings))
        click_in_window(settings_window.btnClose)
        yield 800
        check("config: the settings window takes input while the Add-ons window is open", gone(settings_window))
        settings_window.close()
    addons_dialog.close()
    kit.expected_modals.difference_update(("AddonsDialog", "ComplexWindow4"))

    # --- the settings dialog keeps the chosen decks ----------------------------------------------------------
    kit.step("settings dialog")
    cc.write_settings({"autoColorAllFields": False, "somethingElse": 1})
    dialog = cc.SettingsDialog()
    for row in range(dialog.deckList.count()):
        item = dialog.deckList.item(row)
        item.setSelected(item.text() in ("Demo", "Other"))
    dialog.autoColorCheckBox.setChecked(True)
    dialog.save_settings()
    saved = cc.read_settings()
    check("settings dialog: saves the switch, the chosen decks and keeps other keys",
          saved.get("autoColorAllFields") is True and sorted(saved.get("autoColorDecks", [])) == ["Demo", "Other"]
          and saved.get("somethingElse") == 1, saved)
    reopened = cc.SettingsDialog()
    check("settings dialog: reopens with the same decks highlighted",
          sorted(item.text() for item in reopened.deckList.selectedItems()) == ["Demo", "Other"])

    # --- editor: output matches the Python colouring, and the colours really show ----------------------------
    kit.step("editor")
    add_dialog = dialogs.open("AddCards", mw)
    yield kit.wait(lambda: kit.exposed(add_dialog), "the Add window to appear on screen")
    web = add_dialog.editor.web

    def load(text, deck_id):
        note = col.new_note(basic)
        note["Front"] = text
        add_dialog.set_note(note, deck_id)

    # Smart case: the demo's "async" ignores case (ASYNC is coloured), its "Paris" is exact (paris, PARIS are not).
    sample = ("Ada Lovelace used Paris and async in 1843; asynchronous stays plain. "
              "ASYNC is coloured too, but paris and PARIS are not.")
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": []})
    load(sample, demo)
    yield kit.js_until(web, FIELDS_READY_JS, "the editor fields to render", 20000)
    fields = kit.js_until(web, "(function(){var o=%s;return o[0].indexOf('ColorCoding')>=0?o:null;})()" % FIELDS_JS,
                          "the editor to colour the sample note automatically", 15000)
    yield fields
    spans = kit.js_value(web, EDITOR_SPANS_JS, "the colours of the spans in the editor")
    yield spans
    editor_html = fields.value[0].removesuffix("<br>")  # the editor ends a field with a <br> of its own
    check("editor: field HTML equals the Python output", editor_html == paint(sample), fields.value)
    check("editor: smart case on real notes (ASYNC coloured; paris and PARIS not)",
          ">ASYNC</span>" in editor_html and ">paris</span>" not in editor_html and ">PARIS</span>" not in editor_html
          and ">Paris</span>" in editor_html, editor_html)
    smart = kit.js_value(web, SMART_CASE_JS, "the editor script to colour the smart-case samples")
    yield smart
    check("editor script: smart case (from any case, FROM exact, us/US apart, fallback, boundaries)",
          smart.value == SMART_CASE_EXPECTED, smart.value)
    phrases = kit.js_value(web, PHRASE_JS, "the editor script to colour the phrase samples")
    yield phrases
    check("editor script: a phrase matches across newlines, non-breaking spaces and double spaces",
          phrases.value == PHRASE_EXPECTED, phrases.value)
    parity_matcher = colorize.make_matcher({"groups": PARITY_GROUPS, "entries": PARITY_ENTRIES})
    in_python = [colorize.colorize_html(sample, parity_matcher) for sample in PARITY_SAMPLES]
    in_editor = kit.js_value(web, PARITY_JS % (json.dumps(PARITY_ENTRIES), json.dumps(PARITY_SAMPLES)),
                             "the editor script to colour the parity samples")
    yield in_editor
    check("parity: the samples hold what they should (hints and syntax plain, the words around them coloured)",
          "::which paris}}" in in_python[0] and ">async</span>" in in_python[0] and ">paris</span>" in in_python[9]
          and "[sound:paris.mp3]" in in_python[6], in_python)
    differing = [(sample, py, js) for sample, py, js in zip(PARITY_SAMPLES, in_python, in_editor.value) if py != js]
    check("parity: the editor script and colorize.py give the same HTML (cloze, MathJax, tags, style, comments)",
          not differing, json.dumps(differing, indent=1))
    check("editor: no inline style in the field", "style=" not in editor_html)
    got = {(group, color) for group, color, _weight in spans.value}
    check("editor: spans render in their group's colour", bool(got) and all(color == rgb[group] for group, color in got), spans.value)
    bold = {group: weight for group, _color, weight in spans.value}
    check("editor: People bold, Places normal",
          bold.get("People") in ("700", "bold") and bold.get("Places") in ("400", "normal"), bold)

    # --- deck scope for automatic colouring ----------------------------------------------------------------
    kit.step("deck scope")
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": ["Other"]})
    load(sample, demo)
    yield kit.js_until(web, FIELDS_READY_JS, "the editor fields to render again", 20000)
    yield 2500  # give automatic colouring (which should not happen here) time to happen
    fields = kit.js_value(web, FIELDS_JS, "the editor field HTML")
    yield fields
    check("scope: a deck outside the scope is not auto-coloured", "ColorCoding" not in fields.value[0], fields.value)
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": ["Demo"]})
    load(sample, sub)
    yield kit.js_until(web, "(function(){var o=%s;return o[0].indexOf('ColorCoding')>=0;})()" % FIELDS_JS,
                       "the subdeck note to be auto-coloured (its parent deck is in the scope)", 15000)
    check("scope: a subdeck of a chosen deck is auto-coloured", True)  # the wait above is the check: it times out otherwise
    load("", demo)  # a blank note, so closing the window does not ask "Discard current input?"
    # ...once the editor really shows it and has handed over whatever the previous note still had in flight (a late
    # update from that note would refill the blank one, and the prompt would flake)
    yield kit.js_until(web, "(function(){var o=%s;return o.length>0&&o.every(function(h){return h.replace(/<br>/g,'')==='';});})()"
                       % FIELDS_JS, "the Add window to show the blank note")
    blank_saved = []
    add_dialog.editor.call_after_note_saved(lambda: blank_saved.append(True))
    yield kit.wait(lambda: blank_saved, "the Add window's editor to hand over the blank note")
    add_dialog.close()

    stub = types.SimpleNamespace(card=col.get_note(n2).cards()[0], note=col.get_note(n2), parentWindow=None)
    check("scope: an existing note's deck is found from its card", cc._editor_deck_name(stub) == "Demo::Sub",
          cc._editor_deck_name(stub))

    # --- the new editor (Anki opens it with Shift on Edit): it has no `.note`, so the add-on finds the note by id -----
    # What is checked is the hook's function (colorize_all_fields), the C button and the deck scope on NewEditor, called
    # once the note is on screen, and then the hook itself: the colouring on load of a window's first note and of a note
    # that replaces another (Anki fires the hook before the page shows it, so the add-on waits for the page's load).
    kit.step("new editor")
    cloze_type, reversed_type = col.models.by_name("Cloze"), col.models.by_name("Basic (and reversed card)")
    imports = lambda model: colorize.has_import(col.models.get(model["id"])["css"])  # noqa: E731
    check("new editor: the note types start without the @import", not imports(cloze_type) and not imports(reversed_type))
    ne_notes = []
    for text in ("Paris and {{c1::async}}", "Ada Lovelace in {{c1::Paris}}"):  # in the Other deck, which no later step reads
        note = col.new_note(cloze_type)
        note["Text"] = text
        col.add_note(note, other)
        ne_notes.append(note.id)
    coloured_js = "(function(){var o=%s;return o[0].indexOf('ColorCoding')>=0?o:null;})()" % FIELDS_JS
    shows = lambda marker: ("(function(){var o=%s;return o.length>0&&o[0].replace(/<[^>]*>/g,'').indexOf(%s)>=0;})()"  # noqa: E731
                            % (FIELDS_JS, json.dumps(marker)))  # the text, whether or not it is coloured yet

    def raised_by(call, *args):
        try:
            call(*args)
        except Exception as error:
            return repr(error)
        return None

    def open_new_browser(nid, marker, search=None):
        """A Browser with NewEditor (Shift down) opened on the note (listing the rows `search` finds, the note's own by
        default). A search inside an open one is not used: when it leaves row 0 selected Anki raises no selection
        change, and the editor keeps the previous note."""
        with kit.new_editor():
            window = dialogs.open("Browser", mw, card=col.get_note(nid).cards()[0], search=(search or f"nid:{nid}",))
        editor_class = type(window.editor).__name__
        check("new editor: the Browser opened with NewEditor (Shift down)", editor_class == "NewEditor", editor_class)
        yield kit.wait(lambda: kit.exposed(window), "the Browser to appear on screen")
        yield kit.wait(lambda: window.editor.nid == nid, "the note to load in the Browser's new editor")
        yield kit.js_until(window.editor.web, shows(marker), "the new editor to show the note", 20000)
        return window

    # The Browser, a note that exists: its deck is found from its id. It opens with a scope that leaves it alone, so it
    # starts uncoloured, and the scope is widened for the call.
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": ["Demo"]})
    browser = yield from open_new_browser(ne_notes[0], "Paris and {{c1::async}}")
    web = browser.editor.web
    check("new editor: the note's deck is found from its id", cc._editor_deck_name(browser.editor) == "Other",
          cc._editor_deck_name(browser.editor))
    problem = raised_by(cc.colorize_all_fields, browser.editor)
    check("new editor: colorize_all_fields does not raise (it said: 'NewEditor' object has no attribute 'note')",
          problem is None, problem)
    yield 1500  # give the colouring (which should not happen here) time to happen
    fields = kit.js_value(web, FIELDS_JS, "the new editor's field HTML")
    yield fields
    check("new editor: a note whose deck is outside the scope is not coloured", "ColorCoding" not in fields.value[0], fields.value)
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": ["Other"]})
    problem = raised_by(cc.colorize_all_fields, browser.editor)
    check("new editor: colorize_all_fields does not raise with a scope that includes the deck", problem is None, problem)
    shown = kit.js_until(web, coloured_js, "the new editor to colour a note whose deck is in the scope")
    yield shown
    check("new editor: colorize_all_fields colours a note whose deck is in the scope", "ColorCoding" in shown.value[0], shown.value)
    check("new editor: the note type got the @import", imports(cloze_type))
    browser.close()
    yield kit.wait(lambda: gone(browser), "the Browser to close")

    # The C button works whatever the scope.
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": ["Demo"]})
    browser = yield from open_new_browser(ne_notes[1], "Ada Lovelace in {{c1::Paris}}")
    web = browser.editor.web
    problem = raised_by(cc.performConversion, browser.editor)
    check("new editor: the C button does not raise", problem is None, problem)
    shown = kit.js_until(web, coloured_js, "the C button to colour the note in the new editor")
    yield shown
    check("new editor: the C button colours a note outside the scope", "ColorCoding" in shown.value[0], shown.value)
    browser.close()
    yield kit.wait(lambda: gone(browser), "the Browser to close")

    # Colouring on load, in a window that already shows another note. Anki fires editor_did_load_note before the page has
    # swapped the fields, so the add-on used to colour the previous note's fields and leave the new one plain. Fresh notes:
    # the ones above were coloured (and maybe saved) already. "sentinelone/two" are in no group: they tell the notes apart.
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": ["Other"]})
    swap_ids = []
    # (The Browser lists them by sort field and opens on row 0, so the first note sorts first.)
    for text in ("Ada Lovelace sentinelone {{c1::await}}", "Paris sentineltwo {{c1::async}}"):
        note = col.new_note(cloze_type)
        note["Text"] = text
        col.add_note(note, other)
        swap_ids.append(note.id)
    first_id, second_id = swap_ids
    coloured_with = lambda marker: ("(function(){var o=%s;return o.length>0&&o[0].replace(/<[^>]*>/g,'').indexOf(%s)>=0"  # noqa: E731
                                    "&&o[0].indexOf('ColorCoding')>=0?o:null;})()" % (FIELDS_JS, json.dumps(marker)))
    saved_text = lambda nid: col.get_note(nid)["Text"]  # noqa: E731

    browser = yield from open_new_browser(first_id, "sentinelone", search=f"nid:{first_id},{second_id}")
    web = browser.editor.web
    shown = kit.js_until(web, coloured_with("sentinelone"), "the first note to be coloured on load in a new window")
    yield shown
    check("new editor: a window's first note is coloured on load", "ColorCoding" in shown.value[0], shown.value)
    browser.table.select_single_card(col.get_note(second_id).cards()[0].id)  # what a click on the second row does
    yield kit.wait(lambda: browser.editor.nid == second_id, "the window to move to the second note")
    shown = kit.js_until(web, coloured_with("sentineltwo"), "the second note, which replaced the first, to be coloured on load", 20000)
    yield shown
    check("new editor: a note that replaces another in the window is coloured on load", "ColorCoding" in shown.value[0],
          shown.value)
    check("new editor: ... and shows nothing of the note it replaced", "sentinelone" not in shown.value[0], shown.value)
    # A hook told about the first note can reach the page after the second one replaced it (its deck may be out of the
    # scope, which only the second's own hook checks): what it asks for must not run. The same ask for the second runs.
    for told_nid in (first_id, second_id):
        web.eval(cc._after_note_load_js(types.SimpleNamespace(nid=told_nid),
                                        f"globalThis.__ran = (globalThis.__ran || []).concat(['{told_nid}'])"))
    yield kit.js_until(web, "globalThis.__ran && globalThis.__ran.length > 0 ? globalThis.__ran : null",
                       "the colouring asked for the note on screen to run")
    yield 300  # a colouring asked for the other note would have run by now too
    ran = kit.js_value(web, "globalThis.__ran", "what the colourings that waited for the load did")
    yield ran
    check("new editor: a colouring asked for a note that is no longer shown does not run", ran.value == [str(second_id)], ran.value)
    saved = []
    browser.editor.call_after_note_saved(lambda: saved.append(True))
    yield kit.wait(lambda: saved, "the new editor to hand over the second note")
    yield 800  # the page saves a field 600 ms after it changes
    check("new editor: the second note kept its own text",
          "sentineltwo" in saved_text(second_id) and "sentinelone" not in saved_text(second_id), saved_text(second_id))
    check("new editor: the first note kept its own text",
          "sentinelone" in saved_text(first_id) and "sentineltwo" not in saved_text(first_id), saved_text(first_id))
    browser.close()
    yield kit.wait(lambda: gone(browser), "the Browser to close")

    # Edit Current, the window Shift on Edit opens from the reviewer: the card's own deck.
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": ["Demo"]})
    col.decks.select(demo)
    mw.moveToState("review")
    yield kit.wait(lambda: mw.state == "review" and mw.reviewer.card is not None, "the reviewer to show a card", 20000)
    with kit.new_editor():
        mw.onEditCurrent()
    yield kit.wait(lambda: any(type(w).__name__ == "NewEditCurrent" and kit.exposed(w) for w in QApplication.topLevelWidgets()),
                   "Edit Current (the new one) to appear on screen")
    edit_current = next(w for w in QApplication.topLevelWidgets() if type(w).__name__ == "NewEditCurrent" and kit.exposed(w))
    check("new editor: Edit Current opened with NewEditor", type(edit_current.editor).__name__ == "NewEditor",
          type(edit_current.editor).__name__)
    yield kit.js_until(edit_current.editor.web, FIELDS_READY_JS, "Edit Current's new editor to render its fields", 20000)
    deck_name = cc._editor_deck_name(edit_current.editor)
    check("new editor: Edit Current knows the card's deck", deck_name in ("Demo", "Demo::Sub"), deck_name)
    problem = raised_by(cc.colorize_all_fields, edit_current.editor)
    check("new editor: colorize_all_fields does not raise in Edit Current", problem is None, problem)
    edit_current.close()
    yield kit.wait(lambda: gone(edit_current), "Edit Current to close")
    mw.moveToState("deckBrowser")

    # The Add window: a note with no id yet, so its note type comes from the page.
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": ["Other"]})
    add_window = dialogs.open("NewAddCards", mw)
    yield kit.wait(lambda: kit.exposed(add_window), "the new Add window to appear on screen")
    check("new editor: the Add window has NewEditor", type(add_window.editor).__name__ == "NewEditor",
          type(add_window.editor).__name__)
    # Python only tells this window a note type and a deck (the page keeps the note, so the fields' text in `new_note`
    # never reaches it, and the page stays blank until it gets a note); the text is typed into the first field.
    new_note = col.new_note(reversed_type)
    add_window.set_note(new_note, other)
    yield kit.js_until(add_window.editor.web, FIELDS_READY_JS, "the new Add window's fields to render", 20000)
    typed = kit.js_value(add_window.editor.web,
                         "(function(){var done=false;document.querySelectorAll('*').forEach(function(e){"
                         "if(!done&&e.shadowRoot){var ed=e.shadowRoot.querySelector('anki-editable');"
                         "if(ed){ed.innerHTML='Paris and async';done=true;}}});return done;})()", "the text to be typed")
    yield typed
    check("new editor: text typed into the Add window's first field", typed.value is True, typed.value)
    yield kit.js_until(add_window.editor.web, shows("Paris and async"), "the new Add window to show the text", 20000)
    check("new editor: the Add window's deck is not known to Python, so a deck scope skips it",
          cc._editor_deck_name(add_window.editor) is None, cc._editor_deck_name(add_window.editor))
    problem = raised_by(cc.colorize_all_fields, add_window.editor)
    check("new editor: colorize_all_fields does not raise in the Add window", problem is None, problem)
    problem = raised_by(cc.performConversion, add_window.editor)
    check("new editor: the C button does not raise in the Add window", problem is None, problem)
    shown = kit.js_until(add_window.editor.web, coloured_js, "the C button to colour the note in the new Add window")
    yield shown
    check("new editor: the C button colours a new note", "ColorCoding" in shown.value[0], shown.value)
    yield kit.wait(lambda: imports(reversed_type), "the new note's type to get the @import (read from the page)")
    blank = col.new_note(reversed_type)  # a blank note, so closing the window does not ask "Discard current input?"
    add_window.set_note(blank, other)
    yield kit.js_until(add_window.editor.web, "(function(){var o=%s;return o.length>0&&o.every(function(h){return h.replace(/<br>/g,'')==='';});})()"
                       % FIELDS_JS, "the new Add window to show the blank note")
    saved = []
    add_window.editor.call_after_note_saved(lambda: saved.append(True))
    yield kit.wait(lambda: saved, "the new Add window's editor to hand over the blank note")
    add_window.close()
    yield kit.wait(lambda: gone(add_window), "the new Add window to close")
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": []})

    # --- reviewer: the @import from media works, and a colour change reaches the card ------------------------
    kit.step("reviewer")
    cc.write_settings({"autoColorAllFields": True, "autoColorDecks": []})
    col.decks.select(demo)

    def review():
        """Load the reviewer from scratch: leave it first, so a card from before cannot be mistaken for the new one."""
        mw.moveToState("overview")
        yield kit.js_until(mw.web, "document.querySelectorAll('.ColorCoding').length === 0",
                           "the previous card to leave the screen", 15000)
        yield 500
        mw.moveToState("review")
        yield kit.js_until(mw.web, "document.querySelectorAll('.ColorCoding').length > 0",
                           "the reviewer to show a card with coloured words", 20000)

    yield from review()
    spans = kit.js_value(mw.web, REVIEWER_SPANS_JS, "the colours of the spans in the reviewer")
    yield spans
    check("reviewer: spans render in their group's colour (via @import)",
          bool(spans.value) and all(color == rgb[group] for group, color, _weight in spans.value), spans.value)

    kit.step("change a group's colour")
    config = cc.read_config()
    config["groups"]["Places"]["color"] = "#112233"
    cc.write_config(config)
    with open(css_path, encoding="utf-8") as file:
        check("a group edit rewrites the stylesheet", "#112233" in file.read())
    yield 11000  # Anki's media server lets the webview cache a stylesheet for 10 s
    yield from review()
    spans = kit.js_value(mw.web, REVIEWER_SPANS_JS, "the colours of the spans in the reviewer, after the edit")
    yield spans
    places = [color for group, color, _weight in spans.value if group == "Places"]
    check("reviewer: the new colour shows without touching a note", bool(places) and set(places) == {"rgb(17, 34, 51)"}, spans.value)

    # --- editor: what the editor shows is what gets saved -----------------------------------------------------
    # The checks above read the editor's DOM. This one reads the note itself, after nothing but a click: colouring
    # changes the DOM from script, and Anki only saves what its own field mirror noticed.
    kit.step("editor: colours reach the saved note")
    cc.write_settings({"autoColorAllFields": False})
    cloze_text = ("<ul>\n  <li>The {{c1::Paris}} phase, {{c2::all the async Ada::which Paris}} and "
                  "{{c3::the first Ada\n  Lovelace}}.</li>\n</ul>")  # a phrase split by a newline + indent, as in a real note
    cloze_note = col.new_note(col.models.by_name("Cloze"))
    cloze_note["Text"] = cloze_text
    col.add_note(cloze_note, demo)
    plain_note = col.new_note(basic)
    plain_note["Front"], plain_note["Back"] = "Ada Lovelace used the Zephyrine engine", ""
    col.add_note(plain_note, demo)
    browser = open_browser()
    yield kit.wait(lambda: kit.exposed(browser), "the Browser to appear on screen")

    def open_note(nid):
        browser.search_for(f"nid:{nid}")
        return kit.wait(lambda: browser.editor.note is not None and browser.editor.note.id == nid,
                        "the note to load in the Browser's editor")

    def flush_editor():
        """Save what the editor holds, as closing the window or switching notes does; the note is then in the database."""
        done = []
        browser.editor.call_after_note_saved(lambda: done.append(True))
        yield kit.wait(lambda: done, "the editor to save the note")
        yield 1000  # the update itself runs in the background

    yield open_note(cloze_note.id)
    web = browser.editor.web
    yield kit.js_until(web, FIELDS_READY_JS, "the cloze note's fields to render", 20000)
    cc.performConversion(browser.editor)
    shown = kit.js_until(web, "(function(){var o=%s;return o[0].indexOf('ColorCoding')>=0?o:null;})()" % FIELDS_JS,
                         "the cloze note to be coloured in the editor")
    yield shown
    yield from flush_editor()
    stored = col.get_note(cloze_note.id)["Text"]
    check("saved: a cloze note coloured with the button is stored as the editor shows it",
          stored == shown.value[0].removesuffix("<br>"), stored)
    check("saved: a phrase split by a newline is coloured, and named with plain spaces",
          'data-name="Ada Lovelace"' in stored and ">Ada\n  Lovelace</span>" in stored, stored)
    check("saved: the cloze markup survived", "{{c1::<span" in stored and "{{c3::the first <span" in stored, stored)

    yield open_note(plain_note.id)
    yield kit.js_until(web, "(function(){var o=%s;return o.length>0&&o[0].indexOf('Zephyrine')>=0;})()" % FIELDS_JS,
                       "the plain note to show in the editor")
    chosen = kit.js_value(web, SELECT_WORD_JS % "Zephyrine", "a word to be selected in a focused field")
    yield chosen
    check("saved: the test selected the word it meant to", chosen.value == "Zephyrine", chosen.value)
    cc.assign_selection_to_group(browser.editor, "Places")  # "Set color group": assigns the word, recolours every field
    shown = kit.js_until(web, "(function(){var o=%s;return o[0].indexOf('Zephyrine</span>')>=0?o:null;})()" % FIELDS_JS,
                         "the selected word to be coloured in the editor")
    yield shown
    yield from flush_editor()
    stored = col.get_note(plain_note.id)["Front"]
    check("saved: colouring a selected word in a focused field is stored as the editor shows it",
          stored == shown.value[0].removesuffix("<br>") and ">Zephyrine</span>" in stored, stored)

    # Auto-colouring on load: nothing is clicked, so the note is saved only by leaving it, as a person does.
    cc.write_settings({"autoColorAllFields": True})
    auto = []
    for text in ("Paris and async", "Ada\n  Lovelace in Paris", "async Paris"):
        note = col.new_note(basic)
        note["Front"], note["Back"] = text, "Paris back"
        col.add_note(note, demo)
        auto.append(note.id)
    yield open_note(auto[0])
    yield kit.js_until(web, "(function(){var o=%s;return o.length>1&&o[0].indexOf('ColorCoding')>=0;})()" % FIELDS_JS,
                       "the note to be coloured on load")
    yield 800
    yield open_note(auto[1])  # leave it by selecting another note, with no click and no explicit save
    yield open_note(auto[2])  # and leave that one at once, while its colouring may still be on the way
    yield open_note(auto[0])
    yield 1500
    for nid, label in zip(auto, ("after a pause", "left at once", "left at once, after another")):
        stored = col.get_note(nid)["Front"]
        check(f"saved: a note coloured on load is stored ({label})", "ColorCoding" in stored, stored)
    cc.write_settings({"autoColorAllFields": False})
    browser.close()

    # --- colour suggestions: the dialog, the OpenAI-compatible request, the privacy gate, failures --------------
    kit.step("colour suggestions")
    from . import fake_embeddings
    fake = fake_embeddings.FakeEmbeddings()
    base_url = fake.start()
    groups = {name: {"color": "#cccccc", "bold": False} for name in ("Places", "Cities", "People", "Scientists", "Code")}
    entries = [{"word": "Paris", "group": "Places"}, {"word": "London", "group": "Cities"},
               {"word": "Ada", "group": "People"}, {"word": "Turing", "group": "Scientists"},
               {"word": "async", "group": "Code"}]
    cc.write_settings({"somethingElse": 1})
    settings_path = os.path.join(cc.addon_folder, "user_files", "settings.json")

    dialog = cc.SuggestColorsDialog(groups, entries)
    dialog.show()
    yield kit.wait(lambda: kit.exposed(dialog), "the Suggest Colors dialog to appear on screen")
    check("suggest dialog: starts on OpenAI with its preset",
          dialog.providerCombo.currentData() == "openai" and dialog.addressEdit.text() == "https://api.openai.com/v1"
          and dialog.modelEdit.text() == "text-embedding-3-small", dialog.addressEdit.text())
    check("suggest dialog: says what would leave the computer, and where to",
          "5 group names" in dialog.privacyLabel.text() and "api.openai.com" in dialog.privacyLabel.text(),
          dialog.privacyLabel.text())

    dialog.providerCombo.setCurrentIndex(dialog.providerCombo.findData("ollama"))
    check("suggest dialog: the Ollama preset is a local address and says so",
          dialog.addressEdit.text() == "http://localhost:11434/v1" and "stays on this computer" in dialog.privacyLabel.text(),
          (dialog.addressEdit.text(), dialog.privacyLabel.text()))
    dialog.providerCombo.setCurrentIndex(dialog.providerCombo.findData("custom"))
    dialog.addressEdit.setText(base_url)
    dialog.modelEdit.setText("fake-model")
    dialog.keyEdit.setText("sk-fake-123")
    dialog.providerCombo.setCurrentIndex(dialog.providerCombo.findData("ollama"))
    dialog.providerCombo.setCurrentIndex(dialog.providerCombo.findData("custom"))
    check("suggest dialog: switching service back keeps what was typed for it",
          (dialog.addressEdit.text(), dialog.modelEdit.text(), dialog.keyEdit.text()) == (base_url, "fake-model", "sk-fake-123"))

    kit.step("suggest: a successful request")
    dialog.suggest()
    yield kit.wait(lambda: dialog.btnApply.isEnabled(), "the colour suggestions to arrive", 20000)
    request = fake.requests[-1]
    check("suggest: posts to /v1/embeddings with the model", request["path"] == "/v1/embeddings"
          and request["body"]["model"] == "fake-model", request)
    check("suggest: sends the key as a bearer token", request["authorization"] == "Bearer sk-fake-123")
    check("suggest: sends each group's name and words, sorted by name",
          request["body"]["input"] == ["Cities: London", "Code: async", "People: Ada", "Places: Paris", "Scientists: Turing"],
          request["body"]["input"])
    order = [name for name, _color in dialog.suggested]
    adjacent = lambda a, b: (order.index(a) - order.index(b)) % 5 in (1, 4)  # noqa: E731
    check("suggest: groups with a similar meaning end up next to each other on the wheel",
          adjacent("Places", "Cities") and adjacent("People", "Scientists"), order)
    check("suggest: every group gets its own valid colour",
          len({color for _name, color in dialog.suggested}) == 5 and all(len(c) == 7 and c[0] == "#" for _n, c in dialog.suggested),
          dialog.suggested)
    check("suggest: the preview table lists them all, with the colours",
          dialog.table.rowCount() == 5 and [dialog.table.item(r, 3).text() for r in range(5)] == [c for _n, c in dialog.suggested])
    dialog.checks["Code"].setChecked(False)
    check("suggest: an unticked group keeps its colour", "Code" not in dialog.get_colors() and len(dialog.get_colors()) == 4)
    saved = cc.read_settings()
    check("suggest: the service is remembered, other settings kept",
          saved.get("colorSuggestions") == {"provider": "custom", "baseUrl": base_url, "model": "fake-model",
                                            "apiKey": "sk-fake-123"} and saved.get("somethingElse") == 1, saved)
    if os.name == "posix":
        check("suggest: settings.json is readable by the user only (it may hold a key)",
              os.stat(settings_path).st_mode & 0o777 == 0o600, oct(os.stat(settings_path).st_mode & 0o777))
    again = cc.SuggestColorsDialog(groups, entries)
    check("suggest dialog: reopens on the remembered service", (again.providerCombo.currentData(), again.addressEdit.text(),
          again.modelEdit.text(), again.keyEdit.text()) == ("custom", base_url, "fake-model", "sk-fake-123"))
    again.close()

    kit.step("suggest: what was already embedded is not asked for again")
    sent_before, shown = len(fake.requests), list(dialog.suggested)
    dialog.suggest()
    yield kit.wait(lambda: dialog.btnSuggest.isEnabled(), "the repeated suggestion to finish", 20000)
    check("suggest cache: pressing Suggest again sends nothing and gives the very same colours",
          len(fake.requests) == sent_before and dialog.suggested == shown, (len(fake.requests), sent_before))
    moved = [dict(entry, word="Lisbon") if entry["word"] == "Paris" else entry for entry in entries]
    changed = cc.SuggestColorsDialog(groups, moved)  # one group's words changed: only its description is new
    changed.show()
    yield kit.wait(lambda: kit.exposed(changed), "the second Suggest Colors dialog to appear on screen")
    changed.suggest()
    yield kit.wait(lambda: changed.btnSuggest.isEnabled() and len(fake.requests) > sent_before, "the changed request", 20000)
    inputs = [request["body"]["input"] for request in fake.requests[sent_before:]]
    check("suggest cache: a changed group sends only its own description", inputs == [["Places: Lisbon"]], str(inputs))
    changed.close()
    sent_before = len(fake.requests)
    dialog.refreshCheck.setChecked(True)
    dialog.suggest()
    yield kit.wait(lambda: dialog.btnSuggest.isEnabled() and len(fake.requests) > sent_before, "the refreshed request", 20000)
    inputs = [request["body"]["input"] for request in fake.requests[sent_before:]]
    check("suggest cache: asking again for everything sends every description, once, and is for one run only",
          inputs == [["Cities: London", "Code: async", "People: Ada", "Places: Paris", "Scientists: Turing"]]
          and not dialog.refreshCheck.isChecked(), str(inputs))

    kit.step("suggest cache: the confirmation lists only what would really be sent")
    remote = "https://embeddings.invalid/v1"  # never resolves: a bug here fails fast instead of reaching a real service
    remote_scope = cc.embeddings.cache_scope(remote, "fake-model")
    texts_here = ["Cities: London", "Code: async", "People: Ada", "Places: Paris", "Scientists: Turing"]
    cc.embedding_cache().put(remote_scope, {text: fake_embeddings.vector_for(text) for text in texts_here[1:]})
    asked = []
    cc.askToSend = lambda text, *args, **kwargs: (asked.append(text), (False, False))[1]  # declines: sends nothing
    dialog.addressEdit.setText(remote)
    dialog.suggest()
    check("suggest cache: only the description that is not saved is listed, and the others are counted",
          len(asked) == 1 and "Send these 1 group descriptions" in asked[0] and "Cities: London" in asked[0]
          and "Code: async" not in asked[0] and "4 more were embedded before" in asked[0], str(asked))
    asked.clear()
    cc.embedding_cache().put(remote_scope, {"Cities: London": fake_embeddings.vector_for("Cities: London")})
    dialog.suggest()  # everything is saved now: nothing would leave the computer, so nothing is asked
    yield kit.wait(lambda: dialog.btnSuggest.isEnabled(), "the offline suggestion", 20000)
    check("suggest cache: when everything is saved there is nothing to confirm and no request",
          asked == [] and dialog.suggested == shown, str(asked))
    dialog.addressEdit.setText(base_url)
    cc.askToSend = lambda *args, **kwargs: (True, False)

    kit.step("suggest: failures say what is wrong")
    dialog.refreshCheck.setChecked(True)  # everything is saved by now: ask the service for real
    fake.mode = "unauthorized"
    dialog.suggest()
    yield kit.wait(lambda: dialog.btnSuggest.isEnabled(), "the rejected request to come back", 20000)
    status = dialog.statusLabel.text()
    check("suggest: a rejected key is explained and the key is not shown",
          "HTTP 401" in status and "Incorrect API key" in status and "sk-fake-123" not in status, status)
    fake.mode = "ok"

    asked = []
    cc.askToSend = lambda text, *args, **kwargs: (asked.append(text), (False, False))[1]  # declines: sends nothing
    dialog.addressEdit.setText("https://api.example.com/v1")
    sent_before, saved_before = len(fake.requests), cc.read_settings()
    dialog.suggest()
    check("privacy: a remote service is asked about first, naming the host and the words",
          len(asked) == 1 and "api.example.com" in asked[0] and "Cities: London" in asked[0], asked)
    check("privacy: declining sends nothing, starts nothing and saves nothing",
          dialog.btnSuggest.isEnabled() and len(fake.requests) == sent_before and cc.read_settings() == saved_before)
    dialog.addressEdit.setText(base_url)
    asked.clear()
    cc.askToSend = lambda *args, **kwargs: (True, False)
    sent_before = len(fake.requests)
    dialog.suggest()
    yield kit.wait(lambda: len(fake.requests) > sent_before and dialog.btnSuggest.isEnabled(), "the local request to finish", 20000)
    check("privacy: a service on this computer is not asked about", asked == [])
    check("privacy: ...and the form offers no \"ask before sending\" box for it", not dialog.askCheck.isVisibleTo(dialog))

    kit.step("privacy: \"Don't ask again\" is remembered per host, saved with the service, and can be undone")
    # The box itself: a real QMessageBox, its buttons pressed from a timer inside its event loop. "Don't ask again"
    # only counts with a Yes.
    def answer_box(button, tick, tries=0):
        box = QApplication.activeModalWidget()
        if (box is None or not kit.exposed(box)) and tries < 50:
            QTimer.singleShot(100, lambda: answer_box(button, tick, tries + 1))
            return
        if box is not None:
            box.checkBox().setChecked(tick)
            box.button(button).click()

    kit.expected_modals.add("QMessageBox")
    answers = []
    for button, tick in ((QMessageBox.StandardButton.Yes, True), (QMessageBox.StandardButton.Yes, False),
                         (QMessageBox.StandardButton.No, True)):
        QTimer.singleShot(100, lambda button=button, tick=tick: answer_box(button, tick))
        answers.append(real_ask_to_send("Send these?", None, "Suggest Colors", "api.example.com"))
    kit.expected_modals.discard("QMessageBox")
    check("privacy: the box returns (agreed, don't ask again); the tick counts only with a Yes",
          answers == [(True, True), (True, False), (False, False)], answers)

    # A plain-http remote address plus a key is refused before any request: the run goes through the confirmation and
    # ends in that refusal, so nothing leaves the computer.
    refused = "Refusing to send an API key over plain http"
    host_a, host_b = "http://api.example.com/v1", "http://other.example.com/v1"

    def ask_answering(*answer):
        cc.askToSend = lambda text, *args, **kwargs: (asked.append(text), answer)[1]

    def suggest_until_answered():
        dialog.suggest()
        return kit.wait(lambda: dialog.btnSuggest.isEnabled(), "the Suggest run to finish", 20000)

    asked.clear()
    ask_answering(True, True)  # agrees, and never asks again
    dialog.addressEdit.setText(host_a)
    check("privacy: the form says it asks before sending to a remote host",
          dialog.askCheck.isVisibleTo(dialog) and dialog.askCheck.isChecked() and "api.example.com" in dialog.askCheck.text(),
          dialog.askCheck.text())
    yield suggest_until_answered()
    check("privacy: agreeing with \"Don't ask again\" goes ahead, and the form's box shows it is off",
          len(asked) == 1 and refused in dialog.statusLabel.text() and not dialog.askCheck.isChecked(),
          (asked, dialog.statusLabel.text()))
    check("privacy: ...saved per host next to the service, which keeps its other fields",
          cc.read_settings().get("sendWithoutAsking") == ["api.example.com"]
          and cc.read_settings()["colorSuggestions"]["baseUrl"] == host_a, cc.read_settings())
    asked.clear()
    yield suggest_until_answered()
    check("privacy: a host chosen not to be asked about is not asked about again",
          asked == [] and refused in dialog.statusLabel.text(), (asked, dialog.statusLabel.text()))
    reopened = cc.SuggestColorsDialog(groups, entries)
    check("privacy: a dialog opened later remembers it",
          reopened.addressEdit.text() == host_a and reopened.askCheck.isVisibleTo(reopened) and not reopened.askCheck.isChecked())
    reopened.close()

    ask_answering(False, False)  # declines
    dialog.addressEdit.setText(host_b)
    check("privacy: another host is not covered: the box is ticked again", dialog.askCheck.isChecked(), dialog.askCheck.text())
    dialog.suggest()
    check("privacy: ...and it is asked about", len(asked) == 1 and "other.example.com" in asked[0] and dialog.btnSuggest.isEnabled(), asked)
    dialog.addressEdit.setText(host_a)
    check("privacy: going back to the first host shows its own choice", not dialog.askCheck.isChecked())

    asked.clear()
    dialog.askCheck.setChecked(True)  # the way back
    check("privacy: ticking the form's box is saved at once, with no run needed",
          "sendWithoutAsking" not in cc.read_settings() and "colorSuggestions" in cc.read_settings(), cc.read_settings())
    reopened = cc.SuggestColorsDialog(groups, entries)
    check("privacy: ...so a dialog closed without running and opened later still asks",
          reopened.askCheck.isVisibleTo(reopened) and reopened.askCheck.isChecked(), reopened.askCheck.text())
    reopened.close()
    dialog.suggest()
    check("privacy: ticking the form's box brings the question back", len(asked) == 1 and dialog.btnSuggest.isEnabled(), asked)
    ask_answering(True, False)  # agrees this once
    yield suggest_until_answered()
    check("privacy: ...and a later run keeps it that way: nothing is skipped any more",
          "sendWithoutAsking" not in cc.read_settings(), cc.read_settings())
    asked.clear()
    dialog.addressEdit.setText(base_url)
    cc.askToSend = lambda *args, **kwargs: (True, False)

    fake.stop()
    dialog.refreshCheck.setChecked(True)  # the answers are saved: only asking for real can find the service gone
    dialog.suggest()
    yield kit.wait(lambda: dialog.btnSuggest.isEnabled(), "the unreachable service to be reported", 20000)
    check("suggest: an unreachable service is reported", "Could not reach 127.0.0.1" in dialog.statusLabel.text(),
          dialog.statusLabel.text())

    kit.step("suggest: input problems are caught before any request")
    dialog.addressEdit.setText("ftp://nope")
    dialog.suggest()
    check("suggest: an address that is not http(s) is refused", "not a web address" in dialog.statusLabel.text(), dialog.statusLabel.text())
    dialog.addressEdit.setText(base_url)
    dialog.modelEdit.setText("")
    dialog.suggest()
    check("suggest: a missing model is asked for", "name of an embedding model" in dialog.statusLabel.text(), dialog.statusLabel.text())
    alone = cc.SuggestColorsDialog({"Only": {"color": "#cccccc", "bold": False}}, [])
    alone.suggest()
    check("suggest: one group is not enough", "at least two groups" in alone.statusLabel.text(), alone.statusLabel.text())
    alone.close()
    dialog.close()

    kit.step("suggest: applying in the group manager")

    class Accepting:  # stands in for the dialog: exec() "presses Apply" with these colours
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def get_colors(self):
            return {"Places": "#123456"}

    real_dialog = cc.SuggestColorsDialog
    cc.SuggestColorsDialog = Accepting
    manager = cc.GroupManagerDialog({"Places": {"color": "#000000", "bold": True}, "Code": {"color": "#111111", "bold": False}}, [])
    manager.suggest_colors()
    cc.SuggestColorsDialog = real_dialog
    check("manager: applying changes only the chosen colours and keeps bold",
          manager.groups == {"Places": {"color": "#123456", "bold": True}, "Code": {"color": "#111111", "bold": False}}, manager.groups)
    check("manager: the table shows the new colour", manager.table.item(1, 1).text() == "#123456", manager.table.item(1, 1).text())
    manager.close()

    # --- a group's Edit shows the words inside it; the manager dialog still keeps nothing until Save ---------------
    kit.step("manager: Edit shows the group's words")
    from PyQt6.QtWidgets import QLabel
    real_properties = cc.GroupPropertiesDialog
    created = real_properties("New group")
    check("group dialog: creating a group lists no words (it has none yet)", created.words_list is None)
    created.close()
    listed = real_properties("Names", "#336699", False, words=["us", "Zed", "US"])
    check("group dialog: lists the words it is given, as written and in that order",
          [listed.words_list.item(i).text() for i in range(listed.words_list.count())] == ["us", "Zed", "US"])
    check("group dialog: says how many words there are",
          any(label.text() == "Words in this group (3):" for label in listed.findChildren(QLabel)),
          [label.text() for label in listed.findChildren(QLabel)])
    check("group dialog: the list is for reading (nothing to edit or select)",
          listed.words_list.editTriggers() == QAbstractItemView.EditTrigger.NoEditTriggers
          and listed.words_list.selectionMode() == QAbstractItemView.SelectionMode.NoSelection)
    check("group dialog: still returns the name, colour and bold flag",
          listed.get_data() == ("Names", "#336699", False), listed.get_data())
    listed.close()
    empty = real_properties("Empty", words=[])
    check("group dialog: a group with no words says so, in a row that cannot be selected",
          empty.words_list.count() == 1 and not (empty.words_list.item(0).flags() & Qt.ItemFlag.ItemIsSelectable)
          and "no words yet" in empty.words_list.item(0).text(), empty.words_list.item(0).text())
    empty.close()

    class Peeking:  # stands in for the dialog: records what Edit hands it, then "presses Cancel"
        seen = {}

        def __init__(self, name, color, bold, parent=None, words=None):
            Peeking.seen = {"name": name, "color": color, "bold": bold, "words": words, "parent": parent}

        def exec(self):
            return QDialog.DialogCode.Rejected

    in_groups = {"Names": {"color": "#336699", "bold": False}, "Other": {"color": "#993366", "bold": True}}
    in_entries = [{"word": "us", "group": "Names"}, {"word": "Zed", "group": "Names"}, {"word": "US", "group": "Names"},
                  {"word": "elsewhere", "group": "Other"}, {"word": "loose", "group": ""}]
    manager = cc.GroupManagerDialog(in_groups, in_entries)
    cc.GroupPropertiesDialog = Peeking
    manager.view.edit_group("Names")
    cc.GroupPropertiesDialog = real_properties
    check("manager: Edit hands the dialog the words of that group only, as written and alphabetical",
          Peeking.seen.get("words") == ["us", "US", "Zed"], Peeking.seen.get("words"))
    check("manager: Edit's dialog is a child of the manager's view, so the settings window's modality reaches it",
          Peeking.seen.get("parent") is manager.view and manager.view.window() is manager)
    saved_before = cc.read_config()

    class AddsGroup:
        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return QDialog.DialogCode.Accepted

        def get_data(self):
            return "Kept in the dialog", "#abcdef", False

    cc.GroupPropertiesDialog = AddsGroup
    manager.view.add_group()
    cc.GroupPropertiesDialog = real_properties
    check("manager: an edit shows at once in the dialog", "Kept in the dialog" in manager.groups
          and manager.table.rowCount() == 3, manager.groups)
    check("manager: ...but nothing is stored until it is saved (as the README promises)",
          cc.read_config() == saved_before and "Kept in the dialog" in manager.get_data()[0])
    manager.close()

    # --- reorganize groups: the same service form, but every word is sent (alone) and the answer is a list ----
    kit.step("reorganize: the dialog and what it would send")
    world_groups, world_entries = fake_embeddings.reorganize_world()
    world_words = sorted({entry["word"] for entry in world_entries})
    fake = fake_embeddings.FakeEmbeddings()  # a new one: the suggest section stopped the other
    base_url = fake.start()

    def listing(reorganizing):
        """What the table lists, as comparable tuples: moves and placements by word, splits by their words, merges by
        the pair of groups (which of the two joins the other can flip with the sizes)."""
        rows = []
        for recommendation, _box, _edit in reorganizing._rows:
            words = tuple(sorted(reorganizing.words[i] for i in recommendation.items))
            if recommendation.kind in ("move", "assign"):
                rows.append((recommendation.kind, words[0], recommendation.source, recommendation.target))
            elif recommendation.kind == "split":
                rows.append(("split", words, recommendation.source))
            else:
                rows.append(("merge", frozenset((recommendation.source, recommendation.target))))
        return rows

    tidy = cc.ReorganizeGroupsDialog(world_groups, world_entries)
    tidy.show()
    yield kit.wait(lambda: kit.exposed(tidy), "the Reorganize Groups dialog to appear on screen")
    check("reorganize dialog: shares the service set up for Suggest Colors",
          (tidy.providerCombo.currentData(), tidy.modelEdit.text(), tidy.keyEdit.text()) == ("custom", "fake-model", "sk-fake-123"),
          (tidy.providerCombo.currentData(), tidy.modelEdit.text()))
    check("reorganize dialog: every distinct word of the demo vocabulary is up for analysis",
          sorted(tidy.texts) == world_words and len(world_words) == 33, len(tidy.texts))
    tidy.addressEdit.setText("https://api.example.com/v1")
    label = tidy.privacyLabel.text()
    check("reorganize dialog: says up to all the words go, only the words, and where to",
          "up to 33 distinct words" in label and "api.example.com" in label and "only the words" in label
          and "no group names" in label and "not the ones it embedded before" in label, label)
    tidy.addressEdit.setText(base_url)
    check("reorganize dialog: a service on this computer is said to stay there", "stays on this computer" in tidy.privacyLabel.text(),
          tidy.privacyLabel.text())

    asked = []
    cc.askToSend = lambda text, *args, **kwargs: (asked.append(text), (False, False))[1]  # declines: sends nothing
    tidy.addressEdit.setText("https://api.example.com/v1")
    saved_before = cc.read_settings()
    tidy.analyse()
    check("reorganize privacy: a remote service is asked about first, naming the host, the words and what is left out",
          len(asked) == 1 and "api.example.com" in asked[0] and "Paris" in asked[0] and "no group names" in asked[0], asked)
    check("reorganize privacy: declining sends nothing, starts nothing and saves nothing",
          tidy.btnAnalyse.isEnabled() and not fake.requests and not tidy.analysed and cc.read_settings() == saved_before)

    # "Don't ask again" is the same list in this dialog (plain http + a key is refused before any request, as above)
    asked.clear()
    cc.askToSend = lambda text, *args, **kwargs: (asked.append(text), (True, True))[1]  # agrees, and never again
    tidy.addressEdit.setText(host_a)
    tidy.analyse()
    yield kit.wait(lambda: tidy.btnAnalyse.isEnabled(), "the refused analysis to come back", 20000)
    check("reorganize privacy: \"Don't ask again\" goes ahead and is saved in the same list as Suggest Colors' ",
          len(asked) == 1 and refused in tidy.statusLabel.text() and not tidy.askCheck.isChecked()
          and cc.read_settings().get("sendWithoutAsking") == ["api.example.com"], (asked, tidy.statusLabel.text()))
    asked.clear()
    tidy.analyse()
    yield kit.wait(lambda: tidy.btnAnalyse.isEnabled(), "the second refused analysis to come back", 20000)
    check("reorganize privacy: ...and that host is not asked about again",
          asked == [] and refused in tidy.statusLabel.text(), (asked, tidy.statusLabel.text()))
    tidy.askCheck.setChecked(True)  # back to asking: saved at once, so the list is empty again
    cc.askToSend = lambda *args, **kwargs: (True, False)

    kit.step("reorganize: a successful analysis")
    tidy.addressEdit.setText(base_url)
    tidy.keyEdit.setText("sk-fake-456")
    tidy.analyse()
    yield kit.wait(lambda: tidy.analysed, "the analysis to arrive", 20000)
    sent = [text for request in fake.requests for text in request["body"]["input"]]
    check("reorganize: posts the words to /v1/embeddings in batches, with the model and the key",
          [len(request["body"]["input"]) for request in fake.requests] == [32, 1]
          and all(request["path"] == "/v1/embeddings" and request["body"]["model"] == "fake-model"
                  and request["authorization"] == "Bearer sk-fake-456" for request in fake.requests), fake.requests[:1])
    check("reorganize: sends each distinct word once and nothing else (no group name, no note)",
          sorted(sent) == world_words and all(":" not in text for text in sent), sent)
    expected = {("move", "migraine", "Cities", "Medicine"), ("assign", "Oslo", "", "Cities"),
                ("split", ("cat", "dog", "horse"), "Mixed"), ("merge", frozenset(("Cities", "Countries")))}
    rows = listing(tidy)
    check("reorganize: the default sensitivity lists the clear and likely suggestions, not the borderline one",
          len(rows) == 4 and set(rows) == expected, rows)
    texts_shown = {tidy.table.item(row, 1).text() for row in range(tidy.table.rowCount())}
    check("reorganize: the table says it in plain words",
          {"Move “migraine” from Cities to Medicine", "Put “Oslo” in Cities"} <= texts_shown, texts_shown)
    check("reorganize: only a split gets a name to edit, proposed as a free name",
          [edit.text() for _r, _b, edit in tidy._rows if edit] == ["Mixed 2"]
          and sum(edit is not None for _r, _b, edit in tidy._rows) == 1)
    check("reorganize: the status counts what is listed and what is hidden",
          "1 more at a lower confidence" in tidy.statusLabel.text() and tidy.btnApply.text() == "Apply 4 changes",
          (tidy.statusLabel.text(), tidy.btnApply.text()))

    kit.step("reorganize: what was already embedded is not asked for again")
    sent_before, shown = len(fake.requests), listing(tidy)
    tidy.analyse()
    yield kit.wait(lambda: tidy.btnAnalyse.isEnabled(), "the repeated analysis to finish", 20000)
    check("reorganize cache: analysing again sends nothing and lists the very same suggestions",
          len(fake.requests) == sent_before and listing(tidy) == shown, str(len(fake.requests) - sent_before))
    more = cc.ReorganizeGroupsDialog(world_groups, world_entries + [{"word": "Rome", "group": "Cities"}])
    more.show()
    yield kit.wait(lambda: kit.exposed(more), "the second Reorganize Groups dialog to appear on screen")
    more.analyse()
    yield kit.wait(lambda: more.analysed, "the analysis of the grown vocabulary", 20000)
    inputs = [request["body"]["input"] for request in fake.requests[sent_before:]]
    check("reorganize cache: a new word is the only thing sent", inputs == [["Rome"]], str(inputs))
    more.close()

    remote = "https://embeddings.invalid/v1"  # never resolves: a bug here fails fast instead of reaching a real service
    remote_scope = cc.embeddings.cache_scope(remote, "fake-model")
    cc.embedding_cache().put(remote_scope, {word: fake_embeddings.vector_for(word) for word in world_words if word != "Oslo"})
    asked = []
    cc.askToSend = lambda text, *args, **kwargs: (asked.append(text), (False, False))[1]  # declines: sends nothing
    tidy.addressEdit.setText(remote)
    tidy.analyse()
    check("reorganize cache: the confirmation lists only the word that is not saved, and counts the others",
          len(asked) == 1 and "Send these 1 words" in asked[0] and "Oslo" in asked[0] and "Paris" not in asked[0]
          and "32 more were embedded before" in asked[0], str(asked))
    asked.clear()
    cc.embedding_cache().put(remote_scope, {"Oslo": fake_embeddings.vector_for("Oslo")})
    tidy.analysed = False  # set again by the analysis below, which proves it ran
    tidy.analyse()
    yield kit.wait(lambda: tidy.analysed, "the analysis from the saved embeddings", 20000)
    check("reorganize cache: with every word saved nothing is confirmed or sent, and the suggestions are the same",
          asked == [] and listing(tidy) == shown, str(asked))
    tidy.addressEdit.setText(base_url)
    cc.askToSend = lambda *args, **kwargs: (True, False)
    sent_before = len(fake.requests)
    tidy.refreshCheck.setChecked(True)
    tidy.analyse()
    yield kit.wait(lambda: tidy.btnAnalyse.isEnabled() and len(fake.requests) > sent_before, "the refreshed analysis", 20000)
    inputs = [request["body"]["input"] for request in fake.requests[sent_before:]]
    check("reorganize cache: asking again for everything sends every word once, and is for one run only",
          sorted(text for batch in inputs for text in batch) == world_words and not tidy.refreshCheck.isChecked(),
          str([len(batch) for batch in inputs]))

    sent_before = len(fake.requests)
    tidy.sensitivityCombo.setCurrentIndex(tidy.sensitivityCombo.findData(2))
    wide = listing(tidy)
    check("reorganize: including borderline adds the weak move, with no new request",
          len(wide) == 5 and ("move", "horse", "Mixed", "Cities") in wide and len(fake.requests) == sent_before, wide)
    tidy.sensitivityCombo.setCurrentIndex(tidy.sensitivityCombo.findData(0))
    check("reorganize: clear cases only keeps the clear ones", set(listing(tidy)) == expected, listing(tidy))
    tidy.sensitivityCombo.setCurrentIndex(tidy.sensitivityCombo.findData(1))

    kit.step("reorganize: choosing what to apply")
    for recommendation, box, edit in tidy._rows:
        if recommendation.kind == "merge":
            box.setChecked(False)
        if edit:
            edit.setText("Animals")
    check("reorganize: unticking a row updates the Apply button", tidy.btnApply.text() == "Apply 3 changes", tidy.btnApply.text())
    tidy.sensitivityCombo.setCurrentIndex(tidy.sensitivityCombo.findData(2))
    tidy.sensitivityCombo.setCurrentIndex(tidy.sensitivityCombo.findData(1))
    check("reorganize: a change of sensitivity keeps what was unticked and renamed",
          tidy.btnApply.text() == "Apply 3 changes" and [edit.text() for _r, _b, edit in tidy._rows if edit] == ["Animals"],
          tidy.btnApply.text())
    tidied_groups, tidied_entries, applied = tidy.get_result()
    where = {entry["word"]: entry["group"] for entry in tidied_entries}
    check("reorganize: the ticked suggestions are applied as shown",
          where["migraine"] == "Medicine" and where["Oslo"] == "Cities" and where["bread"] == "Mixed"
          and {where[word] for word in ("cat", "dog", "horse")} == {"Animals"}, where)
    check("reorganize: the unticked join is not made", where["France"] == "Countries" and {"Cities", "Countries"} <= set(tidied_groups))
    others = {group["color"] for name, group in tidied_groups.items() if name != "Animals"}
    new_color = tidied_groups["Animals"]["color"]
    check("reorganize: the new group gets a colour of its own", len(new_color) == 7 and new_color not in others, new_color)
    check("reorganize: it counts what it did, and leaves the dialog's own data alone",
          applied == {"move": 1, "assign": 1, "split": 1} and (tidy.groups, tidy.entries) == fake_embeddings.reorganize_world(),
          applied)
    for recommendation, box, _edit in tidy._rows:
        if recommendation.kind == "merge":
            box.setChecked(True)
    joined_groups, joined_entries, joined = tidy.get_result()
    together = {entry["group"] for entry in joined_entries if entry["word"] in ("Paris", "France")}
    check("reorganize: a ticked join puts both groups' words in one group",
          joined.get("merge") == 1 and len(together) == 1 and together <= set(joined_groups)
          and len({"Cities", "Countries"} & set(joined_groups)) == 1, (joined, together))
    saved = cc.read_settings().get("colorSuggestions")
    colours_again = cc.SuggestColorsDialog(groups, entries)
    check("reorganize: the service is remembered, and Suggest Colors opens on it",
          saved == {"provider": "custom", "baseUrl": base_url, "model": "fake-model", "apiKey": "sk-fake-456"}
          and colours_again.keyEdit.text() == "sk-fake-456", saved)
    colours_again.close()

    kit.step("reorganize: failures say what is wrong")
    tidy.refreshCheck.setChecked(True)  # the words are saved by now: only asking the service for real can be rejected
    fake.mode = "unauthorized"
    tidy.analyse()
    yield kit.wait(lambda: tidy.btnAnalyse.isEnabled(), "the rejected request to come back", 20000)
    status = tidy.statusLabel.text()
    check("reorganize: a rejected key is explained and the key is not shown",
          "HTTP 401" in status and "Incorrect API key" in status and "sk-fake-456" not in status, status)
    check("reorganize: a failed analysis leaves what was listed", len(tidy._rows) == 4 and tidy.btnApply.isEnabled())
    fake.mode = "ok"
    fake.stop()
    tidy.refreshCheck.setChecked(True)  # (still ticked: a failed run keeps it) saved answers would hide the missing service
    tidy.analyse()
    yield kit.wait(lambda: tidy.btnAnalyse.isEnabled(), "the unreachable service to be reported", 20000)
    check("reorganize: an unreachable service is reported", "Could not reach 127.0.0.1" in tidy.statusLabel.text(),
          tidy.statusLabel.text())
    tidy.addressEdit.setText("ftp://nope")
    tidy.analyse()
    check("reorganize: an address that is not http(s) is refused", "not a web address" in tidy.statusLabel.text(), tidy.statusLabel.text())
    tidy.addressEdit.setText(base_url)
    tidy.modelEdit.setText("")
    tidy.analyse()
    check("reorganize: a missing model is asked for", "name of an embedding model" in tidy.statusLabel.text(), tidy.statusLabel.text())
    two = {name: {"color": "#cccccc", "bold": False} for name in ("A", "B")}
    for what, too_little in (("one group", cc.ReorganizeGroupsDialog({"A": two["A"]}, [{"word": w, "group": "A"} for w in "wxyz"])),
                             ("two words", cc.ReorganizeGroupsDialog(two, [{"word": "w", "group": "A"}, {"word": "x", "group": "B"}]))):
        too_little.analyse()
        check(f"reorganize: not enough to go on with {what}", "at least two groups and a few words" in too_little.statusLabel.text(),
              too_little.statusLabel.text())
        too_little.close()
    tidy.close()

    kit.step("reorganize: applying in the group manager")

    class Reorganized:  # stands in for the dialog: exec() "presses Apply" (or Cancel) and hands back this result
        code = QDialog.DialogCode.Accepted
        result = ({"Cities": {"color": "#222222", "bold": False}, "Mixed 2": {"color": "#333333", "bold": False}},
                  [{"word": "Paris", "group": "Mixed 2"}], {"split": 1})

        def __init__(self, *args, **kwargs):
            pass

        def exec(self):
            return Reorganized.code

        def get_result(self):
            return Reorganized.result

    def a_manager():
        return cc.GroupManagerDialog({"Cities": {"color": "#000000", "bold": True}, "Mixed": {"color": "#111111", "bold": False}},
                                     [{"word": "Paris", "group": "Cities"}])

    real_reorganize = cc.ReorganizeGroupsDialog
    cc.ReorganizeGroupsDialog = Reorganized
    manager = a_manager()
    check("manager: has a Reorganize button", manager.btnReorganize.text() == "Reorganize…", manager.btnReorganize.text())
    manager.reorganize()
    check("manager: applying takes the groups and words the dialog made, and the table shows them",
          manager.groups == Reorganized.result[0] and manager.entries == Reorganized.result[1] and manager.table.rowCount() == 2
          and {manager.table.item(row, 0).text() for row in range(2)} == {"Cities", "Mixed 2"}, manager.groups)
    check("manager: words that changed group are flagged, so that saving can say notes need colouring again", manager.needs_recolor)
    manager.close()
    manager = a_manager()
    Reorganized.code = QDialog.DialogCode.Rejected
    manager.reorganize()
    check("manager: cancelling changes nothing", manager.groups == a_manager().groups and not manager.needs_recolor, manager.groups)
    manager.close()
    manager = a_manager()
    Reorganized.code, Reorganized.result = QDialog.DialogCode.Accepted, (dict(manager.groups), list(manager.entries), {})
    manager.reorganize()
    check("manager: a result in which nothing took effect is no reason to remind", not manager.needs_recolor)
    manager.close()
    cc.ReorganizeGroupsDialog = real_reorganize

    reminded = []

    class Saved:  # stands in for the group manager that was closed with Save
        needs_recolor = True

        def __init__(self, groups, entries, parent=None):
            self.pair = (groups, entries)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def get_data(self):
            return self.pair

    real_manager, real_reminder = cc.GroupManagerDialog, cc.remind_to_recolor
    cc.GroupManagerDialog, cc.remind_to_recolor = Saved, lambda parent: reminded.append(parent)
    outside_settings = types.SimpleNamespace(parentWindow=None)
    saved_outside = cc._manage_groups_standalone(outside_settings)
    check("save: after a reorganization the notes' old groups are explained", saved_outside is True and reminded == [None], reminded)
    Saved.needs_recolor = False
    cc._manage_groups_standalone(outside_settings)
    check("save: with nothing reorganized there is no reminder", reminded == [None], reminded)
    cc.GroupManagerDialog, cc.remind_to_recolor = real_manager, real_reminder

    if os.environ.get("COLORCODING_CHECK_TLS"):  # opt-in: needs the internet (and sends nothing but a dummy word)
        kit.step("TLS from Anki's own Python")
        embeddings = importlib.import_module(addon + ".embeddings")
        outcome = []

        def probe():
            try:
                embeddings.request_embeddings(["x"], "https://api.openai.com/v1", "text-embedding-3-small", timeout=10)
                outcome.append("answered without a key (unexpected)")
            except embeddings.EmbeddingError as error:
                outcome.append(str(error))

        threading.Thread(target=probe, daemon=True).start()
        yield kit.wait(lambda: outcome, "the TLS probe to finish", 20000)
        check("TLS: api.openai.com is reached over https and answers 401 (no key)", "HTTP 401" in outcome[0], outcome[0])


kit.start(scenario)
