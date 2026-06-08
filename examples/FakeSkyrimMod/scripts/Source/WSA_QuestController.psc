Scriptname WSA_QuestController extends Quest

Int Property TimesCompiled Auto

Event OnInit()
  Debug.Trace("WarpShell Alpha sample quest started")
  TimesCompiled = TimesCompiled + 1
EndEvent

Function StartDemo()
  Debug.Notification("WarpShell fake Papyrus workflow is alive")
EndFunction
