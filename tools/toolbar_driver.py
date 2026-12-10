"""Driver for check_toolbar.py: runs inside the throwaway Anki and checks that the add-on's C and G buttons are in
the editor's toolbar (really there, visible, inside the window) in the Add window, the Browser and Edit Current.
NOT part of the shipped add-on."""
import json
import os

from aqt import dialogs, mw
from PyQt6.QtWidgets import QApplication

from . import driver_kit as kit

OUT = os.environ["COLORCODING_SHOTS_OUT"]

# Every button in the top strip of the editor page, as [command, id, title, text, left, width, top, visible].
TOOLBAR_JS = """(function(){
    var out = {width: window.innerWidth, buttons: []};
    Array.from(document.querySelectorAll('button')).forEach(function(b){
        var r = b.getBoundingClientRect();
        if (r.top > 140) return;
        var s = getComputedStyle(b);
        out.buttons.push([b.getAttribute('data-command') || '', b.id || '', (b.title || '').slice(0, 50),
                          (b.textContent || '').trim().slice(0, 10), Math.round(r.left), Math.round(r.width),
                          Math.round(r.top), s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0]);
    });
    return JSON.stringify(out);
})()"""
FIELDS_READY_JS = ("(function(){var n=0;document.querySelectorAll('*').forEach(function(e){if(e.shadowRoot){"
                   "var ed=e.shadowRoot.querySelector('anki-editable');if(ed)n++;}});return n>=2;})()")
COMMANDS = ("foo", "colorcoding_setgroup")  # the C and G buttons' commands, as Editor.addButton was given them


def closed(window):
    try:
        return not window.isVisible()
    except RuntimeError:
        return True


def report(label, editor):
    """Log what the toolbar of `editor` holds and check our two buttons are in it, visible and inside the page."""
    answer = kit.js_value(editor.web, TOOLBAR_JS, f"{label}'s toolbar to be read")
    yield answer
    data = json.loads(answer.value)
    editor.parentWindow.grab().save(os.path.join(OUT, label.replace(" ", "-") + ".png"))
    kit.log(f"{label}: page width {data['width']}px, toolbar buttons: " + json.dumps(data["buttons"]))
    for command in COMMANDS:
        found = [b for b in data["buttons"] if b[0] == command]
        kit.check(f"{label}: the {command} button is in the toolbar", bool(found), data["buttons"])
        if found:
            _, _, _, _, left, width, _, visible = found[0]
            kit.check(f"{label}: the {command} button is visible and inside the page",
                      visible and left >= 0 and left + width <= data["width"], found[0])


def scenario():
    col = mw.col
    note = col.new_note(col.models.by_name("Basic"))
    note["Front"], note["Back"] = "hello", "world"
    col.add_note(note, col.decks.id("Default"))

    kit.step("the Add window")
    add = dialogs.open("AddCards", mw)
    add.resize(1000, 460)
    yield kit.wait(lambda: kit.exposed(add), "the Add window to appear on screen")
    yield kit.js_until(add.editor.web, FIELDS_READY_JS, "the Add window's fields to render", 20000)
    yield from report("add", add.editor)
    add.close()

    kit.step("the Browser")
    browser = dialogs.open("Browser", mw)
    yield kit.wait(lambda: kit.exposed(browser), "the Browser to appear on screen")
    browser.search_for(f"nid:{note.id}")
    yield kit.wait(lambda: browser.editor.note is not None and browser.editor.note.id == note.id,
                   "the note to load in the Browser's editor")
    yield kit.js_until(browser.editor.web, FIELDS_READY_JS, "the Browser's fields to render", 20000)
    yield from report("browser", browser.editor)
    browser.close()

    kit.step("Edit Current")
    mw.moveToState("review")
    yield kit.wait(lambda: mw.reviewer.card is not None, "a card to be shown in the reviewer", 20000)
    mw.onEditCurrent()
    yield kit.wait(lambda: any(type(w).__name__ == "EditCurrent" and not closed(w)
                               for w in QApplication.topLevelWidgets()), "the Edit Current window")
    edit = next(w for w in QApplication.topLevelWidgets() if type(w).__name__ == "EditCurrent" and not closed(w))
    yield kit.js_until(edit.editor.web, FIELDS_READY_JS, "Edit Current's fields to render", 20000)
    yield from report("edit current", edit.editor)
    edit.close()
    yield kit.wait(lambda: closed(edit), "Edit Current to close")

    kit.step("the new editor (Shift+E while reviewing)")
    window = dialogs.open("NewEditCurrent", mw)
    yield kit.wait(lambda: kit.exposed(window), "the new editor's Edit Current to open")
    kit.check("new editor: it is the new editor", not hasattr(window.editor, "note"), type(window.editor).__name__)
    yield 3000  # the new editor has no FIELDS_READY marker we know of: let it load
    yield from report("new editor", window.editor)
    window.close()
    yield kit.wait(lambda: closed(window), "the new editor's Edit Current to close")


kit.start(scenario)
