"""Mailkarten und großes natives Ribbon in der Sortware-Designsprache."""
from __future__ import annotations
import hashlib
from PySide6.QtCore import Qt, QSize, QRect, QEvent, Signal
from PySide6.QtGui import QColor,QFont,QIcon,QPalette,QPainter,QPen
from PySide6.QtWidgets import (QStyledItemDelegate,QStyleOptionViewItem,QStyle,QFrame,QWidget,QHBoxLayout,QVBoxLayout,QScrollArea,QSizePolicy,QLayout,QStackedWidget)
from ui.shell import ICON_AKZENT,svg_icon
from ui.ribbon import ICONS,RibbonShell,_flat_groups,ist_sep

ROW=Qt.ItemDataRole.UserRole
CARD=ROW+1
BADGE=ROW+2

def identity_color(value):
    choices=[ICON_AKZENT[k] for k in ("user","plus","folder","edit","mail","trash","swap","group")]
    return QColor(choices[int.from_bytes(hashlib.sha256(str(value).encode()).digest()[:2],"big")%len(choices)])

def _fg(palette,color):
    return palette.color(QPalette.ColorRole.HighlightedText if color else QPalette.ColorRole.Text)

class MailCardDelegate(QStyledItemDelegate):
    """Echte Listeneinträge mit Avatar, Sender, Zeitpunkt, Betreff und Vorschau."""
    starClicked=Signal(object)
    def sizeHint(self,option,index):
        return QSize(240,82)
    def paint(self,painter,option,index):
        card=index.data(CARD)
        if not card:return super().paint(painter,option,index)
        opt=QStyleOptionViewItem(option);self.initStyleOption(opt,index)
        opt.text="";opt.icon=QIcon()
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
        r=option.rect;selected=bool(option.state&QStyle.State_Selected)
        palette=option.palette
        fg=_fg(palette,selected);muted=QColor(fg);muted.setAlpha(175)
        p=painter;p.save();p.setClipRect(r);p.setRenderHint(QPainter.Antialiasing)
        circle=QRect(r.x()+10,r.y()+15,42,42)
        bg=identity_color(card["identity"]);p.setPen(Qt.NoPen);p.setBrush(bg);p.drawEllipse(circle)
        font=QFont(option.font);font.setPixelSize(16);font.setBold(True);p.setFont(font)
        p.setPen(QColor("#1e1e1e") if bg.lightness()>155 else QColor("#ffffff"))
        p.drawText(circle,Qt.AlignCenter,card["initials"])
        x=r.x()+62;right=r.right()-12;star_x=right-17;date_width=68
        dot=identity_color(card["account"]);p.setPen(Qt.NoPen);p.setBrush(dot);p.drawEllipse(x,r.y()+16,7,7)
        font=QFont(option.font);font.setBold(not card["seen"]);p.setFont(font);p.setPen(fg)
        metrics=p.fontMetrics();sender_rect=QRect(x+12,r.y()+8,max(1,star_x-date_width-x-15),23)
        p.drawText(sender_rect,Qt.AlignVCenter,metrics.elidedText(card["sender"],Qt.ElideRight,sender_rect.width()))
        font.setBold(False);p.setFont(font);p.setPen(muted)
        p.drawText(QRect(star_x-date_width,r.y()+8,date_width-3,23),Qt.AlignRight|Qt.AlignVCenter,p.fontMetrics().elidedText(card["date"],Qt.ElideLeft,date_width-3))
        star_color=ICON_AKZENT["star"] if card["flagged"] else muted.name()
        svg_icon(ICONS["star"],star_color,17).paint(p,QRect(star_x,r.y()+10,17,17))
        font.setBold(not card["seen"]);p.setFont(font);p.setPen(fg if not card["seen"] else muted)
        subject=QRect(x,r.y()+31,max(1,right-x),20)
        p.drawText(subject,Qt.AlignVCenter,p.fontMetrics().elidedText(card["subject"],Qt.ElideRight,subject.width()))
        font.setBold(False);p.setFont(font);p.setPen(muted)
        snippet=QRect(x,r.y()+52,max(1,right-x),20)
        p.drawText(snippet,Qt.AlignVCenter,p.fontMetrics().elidedText(card["summary"],Qt.ElideRight,snippet.width()))
        border=QColor(palette.color(QPalette.Mid));border.setAlpha(100)
        p.setPen(QPen(border,1));p.drawLine(r.left()+6,r.bottom(),r.right()-6,r.bottom())
        p.restore()
    def editorEvent(self,event,model,option,index):
        if event.type()==QEvent.MouseButtonRelease and event.button()==Qt.LeftButton and index.data(CARD):
            r=option.rect
            if QRect(r.right()-34,r.y()+3,30,30).contains(event.position().toPoint()):
                self.starClicked.emit(index.data(ROW));return True
        return super().editorEvent(event,model,option,index)

class FolderBadgeDelegate(QStyledItemDelegate):
    def sizeHint(self,option,index):
        size=super().sizeHint(option,index);size.setHeight(max(size.height(),29));return size
    def paint(self,painter,option,index):
        opt=QStyleOptionViewItem(option);self.initStyleOption(opt,index)
        title=opt.text;icon=QIcon(index.data(Qt.DecorationRole)) if isinstance(index.data(Qt.DecorationRole),QIcon) else QIcon(opt.icon);opt.text="";opt.icon=QIcon()
        opt.widget.style().drawControl(QStyle.CE_ItemViewItem,opt,painter,opt.widget)
        r=option.rect;ref=index.data(ROW) or {};count=index.data(BADGE)
        p=painter;p.save();p.setClipRect(r);p.setRenderHint(QPainter.Antialiasing)
        selected=bool(option.state&QStyle.State_Selected)
        color=_fg(option.palette,selected)
        font=QFont(option.font);font.setBold(font.bold() or bool(ref.get("all") or ref.get("firm_group") or (ref.get("account") and not ref.get("folder"))));p.setFont(font)
        x=r.left()+3
        if ref.get("quick"):
            p.setPen(Qt.NoPen);p.setBrush(identity_color(ref["account"]));p.drawEllipse(x+2,r.center().y()-4,8,8);x+=14
        elif not icon.isNull():
            icon.paint(p,QRect(x,r.center().y()-8,16,16));x+=20
        end=r.right()-4
        if count:
            label=str(count);w=max(20,p.fontMetrics().horizontalAdvance(label)+9)
            badge=QRect(r.right()-w-3,r.center().y()-9,w,18)
            bg=option.palette.color(QPalette.Highlight);p.setBrush(bg);p.setPen(Qt.NoPen);p.drawRoundedRect(badge,9,9)
            p.setPen(option.palette.color(QPalette.HighlightedText));p.drawText(badge,Qt.AlignCenter,label)
            end=badge.left()-4
        p.setPen(color)
        text=QRect(x,r.y(),max(0,end-x),r.height())
        p.drawText(text,Qt.AlignVCenter,p.fontMetrics().elidedText(title,Qt.ElideRight,text.width()));p.restore()

def mail_icon_button(name,label,parent,slot,*,text=False):
    """Standard-CommandButton ohne dauerhaften Rahmen, bei Bedarf beschriftet."""
    from ui.compact_commands import CommandButton,style_command
    button=CommandButton(parent);button.setObjectName("mailInlineAction");button.setText(label)
    button.setIcon(svg_icon(ICONS.get(name,ICONS["_default"]),ICON_AKZENT.get(name,"#94a3b8"),18))
    style_command(button,{"label":label,"show_text":text});button.setIconSize(QSize(16,16));button.setFixedHeight(28)
    if not text:button.setFixedWidth(28)
    button.setCursor(Qt.PointingHandCursor);button.clicked.connect(slot)
    # Use the same borderless hover surface as the native ribbon, without
    # a permanently outlined individual square.
    button.setStyleSheet("QToolButton#mailInlineAction {border:none;background:transparent;padding:0;} QToolButton#mailInlineAction:hover {background:palette(midlight);} QToolButton#mailInlineAction:checked {background:palette(highlight);}")
    return button

class InlineFullRibbon(QFrame):
    """Originaler Gruppenbauer und responsiver Band-Fitter in der Seitenbreite."""
    def __init__(self,parent=None):
        super().__init__(parent);self.setObjectName("ribbonBody");self.setFrameShape(QFrame.NoFrame)
        self._band_groesse="normal";self._band_mindest=None;self._signature=None;self._fit_visibility=None
        self._buttons=[];self._group_frames=[];self._separatoren=[];self._sichtbar_buttons=[];self._redundant_buttons=[]
        self._actions={};self._redundanz_an=False;self._collapsed=False;self._presentation_preferences=(False,"klassisch")
        self.row=QHBoxLayout(self);self.row.setContentsMargins(3,1,3,1);self.row.setSpacing(2)
        self.row.setSizeConstraint(QLayout.SetNoConstraint)
        self.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self._body={"scroll":self,"lay":self.row}
        self._fitting=False;self.setFixedHeight(88)
    def _vis(self,title):return True
    def configure(self,entries,actions):
        self._actions=actions
        specs=[e for e in entries if not e.get("hidden") and (ist_sep(e) or callable(actions.get(e.get("key"))))]
        signature=(repr(specs),self._band_groesse)
        if signature!=self._signature:
            self._signature=signature;self._fit_visibility=None
            while self.row.count():
                item=self.row.takeAt(0)
                if item.widget():item.widget().hide();item.widget().deleteLater()
            self._buttons=[];self._group_frames=[];self._separatoren=[];self._sichtbar_buttons=[];self._redundant_buttons=[]
            self._body={"scroll":self,"lay":self.row}
            for g in _flat_groups(specs):
                if not g.get("aktionen"):continue
                if self.row.count():
                    sep=QFrame();sep.setObjectName("RibbonSeparator");sep.setFixedWidth(1);self.row.addWidget(sep);self._separatoren.append((sep,None,None))
                frame=RibbonShell._make_group(self,g,actions);self.row.addWidget(frame)
            self.row.addStretch(1)
        self.refresh()
    def set_presentation(self,mode,band_groesse="normal",minimum=None):
        self._presentation_preferences=(False,mode)
        self._band_groesse=band_groesse;self._band_mindest=minimum
        self.fit()
    def fit(self):
        if self._fitting or not self._buttons or self.width()<160:return
        self._fitting=True
        try:
            from ui.responsive_ribbon import fit_body
            compact = fit_body(self,self._body)
            # Keep the docked band visually connected to the navigation.
            # Native group widths remain untouched; only the internal upper
            # inset is tighter than a full-width band.
            for frame, _ in self._group_frames:
                group = frame.layout()
                if group is not None:
                    margin = group.contentsMargins()
                    top = 0 if compact else 2
                    if margin.top() != top:
                        group.setContentsMargins(margin.left(), top, margin.right(), margin.bottom())
            # The fitter may change the required height after the first show or
            # a resize. Keep the inline host equal to the real fitted band;
            # a stale stack height can clip buttons in compact presentation.
            self.row.activate()
            height = max(RibbonShell._band_boden(self), self.minimumSizeHint().height(),
                         self.row.minimumSize().height())
            if self.height() != height or self.minimumHeight() != height:
                self.setFixedHeight(height)
            host = self.parentWidget()
            if isinstance(host, QStackedWidget) and host.currentWidget() is self:
                if host.minimumHeight() != height or host.maximumHeight() != height:
                    host.setFixedHeight(height)
        finally:self._fitting=False
    def refresh(self):
        for btn,spec,slot,enabled in self._buttons:
            state=bool(slot) and (bool(enabled()) if callable(enabled) else True)
            if btn.isEnabled()!=state:btn.setEnabled(state)
        visible=tuple(bool(fn()) if callable(fn) else True for _,fn in self._sichtbar_buttons)
        if visible!=self._fit_visibility:
            self._fit_visibility=visible
            for (btn,_),state in zip(self._sichtbar_buttons,visible):btn.setVisible(state)
            # Enable-only changes do not alter any geometry. Avoid revealing
            # overflow-hidden buttons and laying out the whole bar again.
            if self.isVisible():self.fit()
    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.fit()
    def showEvent(self,event):
        super().showEvent(event);self.fit()
