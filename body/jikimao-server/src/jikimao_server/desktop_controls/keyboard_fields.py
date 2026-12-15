"""Identify native classic QQ and web editors without reading their messages."""

from .policy import Refused, _RISK, _SECRET, _clean, _fold, require

_QQ = "请先打开一个 QQ 聊天窗口，确认输入框为空。这次没有发送。"
_WEB = "请先点一下要输入的网页文本框，地址栏、密码框和搜索栏不能代填。"
_DRAFT = "网页输入框已有内容，未覆盖或发送。"
_UNCONFIRMED = "没能确认网页中的文字，请核对输入框，未发送。"


def classic_qq(win):
    return win.app == "qq" and win.kind.casefold() == "txguifoundation"


def qq_box(probe, root, win, recipient, *, minimized=False):
    # Classic QQ has a windowless MSAA edit named 输入. It reports neither
    # IsKeyboardFocusable nor a UIA runtime ID. Require a single edit, the
    # chat-specific action and a non-generic caption in the same native HWND.
    from .keyboard_target import conversation
    primary = win.title.strip()
    require(primary and _clean(primary) and not _RISK.search(_fold(primary))
            and not _SECRET.search(primary) and _fold(primary) not in {
                "qq", "腾讯qq", "qq聊天", "qq消息", "qq主面板", "主面板", "消息管理器", "qq设置"}, _QQ)
    name = conversation(win, [], recipient or primary)
    edits = list(probe._find(root, probe.editors))
    require(len(edits) == 1, _QQ)
    item = edits[0]
    require(item.CurrentProcessId == win.pid and item.CurrentControlType == 50004
            and item.CurrentIsEnabled and (minimized or not item.CurrentIsOffscreen) and not item.CurrentIsPassword
            and item.CurrentName == "输入" and item.GetCurrentPropertyValue(30095) == 42, _QQ)
    # Check the label without ever invoking, clicking or focusing that button.
    send = probe.api.CreatePropertyCondition(30005, "发送(&S)")
    controls = list(probe._find(root, send))
    require(len(controls) == 1 and controls[0].CurrentControlType == 50000
            and controls[0].CurrentProcessId == win.pid and (minimized or not controls[0].CurrentIsOffscreen), _QQ)
    if not minimized:
        bounds = item.CurrentBoundingRectangle
        require(win.rect[0] <= bounds.left < bounds.right <= win.rect[2]
                and win.rect[1] <= bounds.top < bounds.bottom <= win.rect[3], _QQ)
    return item, (probe._runtime_id(root), name, "qq-edit", tuple(item.GetRuntimeId() or ()))


def web_box(probe, root, win):
    from .keyboard_uia import _suitable
    # A writable Edit must belong to one top-level web document. Do not
    # treat a browser's editable address bar or the whole document as an edit.
    focused = [i for i in probe._find(root, probe.editors) if i.CurrentHasKeyboardFocus]
    require(len(focused) == 1, _WEB)
    item = focused[0]
    hints = " ".join(p for prop in ("CurrentAriaRole", "CurrentHelpText", "CurrentLocalizedControlType")
                     if isinstance(p := getattr(item, prop, ""), str))
    require(item.CurrentControlType == 50004 and item.CurrentProcessId == win.pid and item.CurrentIsEnabled
            and not item.CurrentIsPassword and not item.CurrentIsOffscreen and item.CurrentIsKeyboardFocusable
            and _suitable(probe._control(item) + " " + hints, item.CurrentName or "", False), _WEB)
    node, document = item, None
    root_id = probe._runtime_id(root)
    for _ in range(36):
        probe.guard()
        node = probe.api.ControlViewWalker.GetParentElement(node)
        require(node and node.CurrentProcessId == win.pid, _WEB)
        if probe._runtime_id(node) == root_id:
            break
        if node.CurrentControlType == 50030:
            require(document is None and not node.CurrentIsPassword and not node.CurrentIsOffscreen, _WEB)
            document = probe._runtime_id(node)
    else:
        raise Refused(_WEB)
    require(document, _WEB)
    return item, (root_id, document, probe._runtime_id(item))
