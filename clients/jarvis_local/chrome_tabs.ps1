# Pestanas del grupo de Claude in Chrome (Jarvis) via UI Automation de Windows.
#   -Action select : activa la primera pestana del grupo de Claude cuyo nombre contiene -Match (para que el video suene)
#   -Action close  : cierra las pestanas del grupo de Claude cuyo nombre contiene -Match (la cancion anterior)
# Solo toca pestanas del grupo de Claude (su nombre accesible incluye "Claude"); nunca las del usuario.
param([Parameter(Mandatory=$true)][ValidateSet("select","close")][string]$Action, [string]$Match = "YouTube")
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
$A = [System.Windows.Automation.AutomationElement]; $S = [System.Windows.Automation.TreeScope]
$tabCond = New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::TabItem)
$btnCond = New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)
$wins = $A::RootElement.FindAll($S::Children, (New-Object System.Windows.Automation.PropertyCondition($A::ClassNameProperty, "Chrome_WidgetWin_1")))
$done = 0
foreach ($w in $wins) {
  if (-not $w.Current.Name.EndsWith("Google Chrome")) { continue }
  foreach ($t in $w.FindAll($S::Descendants, $tabCond)) {
    $name = $t.Current.Name
    if (-not ($name -like "*$Match*" -and $name -like "*Claude*")) { continue }
    if ($Action -eq "select") {
      $p = $null
      if ($t.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$p)) { $p.Select(); $done++; break }
    } else {
      foreach ($b in $t.FindAll($S::Descendants, $btnCond)) {
        $ip = $null
        if ($b.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$ip)) { $ip.Invoke(); $done++; break }
      }
    }
  }
  if ($Action -eq "select" -and $done -gt 0) { break }
}
Write-Output $done
