Scriptname WSA_Utility extends ObjectReference

String Property DemoName = "WarpShell" Auto

Function Ping()
  Debug.Trace("Ping from " + DemoName)
EndFunction

Function NeedsReview()
  ; WARN: This sample warning is intentional. It lets you test compiler warnings.
EndFunction
