# Runs on the guest's desktop. Reads the software's controls as text and does clicks and keys.
# One JSON command per line on port 2224, one JSON answer per line. The first line is the token.
Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes, WindowsBase, System.Web.Extensions
$code = @'
using System; using System.Collections.Generic; using System.Diagnostics; using System.IO; using System.Net;
using System.Net.Sockets; using System.Runtime.InteropServices; using System.Text; using System.Threading;
using System.Web.Script.Serialization; using System.Windows.Automation;
public class Agent {
  [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] static extern void mouse_event(uint f, int x, int y, int d, UIntPtr e);
  [DllImport("user32.dll")] static extern void keybd_event(byte k, byte s, uint f, UIntPtr e);
  [DllImport("user32.dll")] static extern uint SendInput(uint n, INPUT[] i, int size);
  [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int n);
  [DllImport("kernel32.dll")] static extern IntPtr GetConsoleWindow();
  [StructLayout(LayoutKind.Sequential)] struct KEY { public ushort vk, scan; public uint flags, time; public IntPtr extra; }
  [StructLayout(LayoutKind.Explicit, Size = 40)] struct INPUT { [FieldOffset(0)] public uint type; [FieldOffset(8)] public KEY key; }
  static CacheRequest req; static List<object> rows; static JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = int.MaxValue };
  static Dictionary<string, CacheRequest> more = new Dictionary<string, CacheRequest>();

  static CacheRequest Ask(TreeScope scope, AutomationPattern[] patterns, params AutomationProperty[] list) {
    var r = new CacheRequest { TreeScope = scope, TreeFilter = Automation.RawViewCondition };
    foreach (var p in patterns) r.Add(p); foreach (var p in list) r.Add(p); return r;
  }
  // Every value costs the software a moment, so each kind of control is only asked for what it can have.
  static void Setup() {
    req = Ask(TreeScope.Subtree, new AutomationPattern[0], AutomationElement.NameProperty, AutomationElement.ClassNameProperty,
      AutomationElement.AutomationIdProperty, AutomationElement.ControlTypeProperty, AutomationElement.IsEnabledProperty,
      AutomationElement.IsOffscreenProperty, AutomationElement.BoundingRectangleProperty);
    var value = Ask(TreeScope.Element, new AutomationPattern[] { ValuePattern.Pattern }, ValuePattern.ValueProperty);
    var range = Ask(TreeScope.Element, new AutomationPattern[] { RangeValuePattern.Pattern }, RangeValuePattern.MinimumProperty,
      RangeValuePattern.ValueProperty, RangeValuePattern.MaximumProperty, RangeValuePattern.SmallChangeProperty);
    var toggle = Ask(TreeScope.Element, new AutomationPattern[] { TogglePattern.Pattern }, TogglePattern.ToggleStateProperty);
    var item = Ask(TreeScope.Element, new AutomationPattern[] { SelectionItemPattern.Pattern }, SelectionItemPattern.IsSelectedProperty);
    var fold = Ask(TreeScope.Element, new AutomationPattern[] { ExpandCollapsePattern.Pattern, SelectionItemPattern.Pattern },
      ExpandCollapsePattern.ExpandCollapseStateProperty, SelectionItemPattern.IsSelectedProperty);
    more["Edit"] = value; more["Slider"] = more["ScrollBar"] = range; more["Button"] = more["CheckBox"] = toggle;
    more["RadioButton"] = more["ListItem"] = more["TabItem"] = item; more["TreeItem"] = more["Group"] = fold;
  }
  static double Round(double v) { return double.IsNaN(v) || double.IsInfinity(v) ? 0 : Math.Round(v, 4); }
  static void Row(AutomationElement e, int depth, int win) {
    var c = e.Cached; var r = c.BoundingRectangle; object o; CacheRequest q; var kids = e.CachedChildren;
    var n = new Dictionary<string, object>(); var type = c.ControlType.ProgrammaticName.Replace("ControlType.", "");
    n["d"] = depth; n["w"] = win; n["type"] = type;
    n["class"] = c.ClassName; n["id"] = c.AutomationId; n["name"] = c.Name; n["on"] = c.IsEnabled; n["off"] = c.IsOffscreen;
    if (!r.IsEmpty) n["box"] = new int[] { (int)r.X, (int)r.Y, (int)r.Width, (int)r.Height };
    if (!r.IsEmpty && more.TryGetValue(type, out q) && c.ClassName != "RepeatButton" && !c.AutomationId.EndsWith("creaseButton")) {
      e = e.GetUpdatedCache(q);
      if (e.TryGetCachedPattern(ValuePattern.Pattern, out o)) n["value"] = ((ValuePattern)o).Cached.Value;
      if (e.TryGetCachedPattern(TogglePattern.Pattern, out o)) n["toggle"] = ((TogglePattern)o).Cached.ToggleState.ToString();
      if (e.TryGetCachedPattern(RangeValuePattern.Pattern, out o)) { var v = ((RangeValuePattern)o).Cached;
        n["range"] = new double[] { Round(v.Minimum), Round(v.Value), Round(v.Maximum), Round(v.SmallChange) }; }
      if (e.TryGetCachedPattern(SelectionItemPattern.Pattern, out o)) n["selected"] = ((SelectionItemPattern)o).Cached.IsSelected;
      if (e.TryGetCachedPattern(ExpandCollapsePattern.Pattern, out o)) n["expand"] = ((ExpandCollapsePattern)o).Cached.ExpandCollapseState.ToString();
    }
    rows.Add(n);
    foreach (AutomationElement k in kids) Row(k, depth + 1, win);
  }
  delegate bool Each(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] static extern bool EnumWindows(Each e, IntPtr l);
  [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  static uint software = 0;
  static List<AutomationElement> Dialogs() {
    var own = (uint)Process.GetCurrentProcess().Id; var all = new List<AutomationElement>();
    EnumWindows(delegate(IntPtr h, IntPtr l) { uint p; if (IsWindowVisible(h)) { GetWindowThreadProcessId(h, out p);
      try { var e = AutomationElement.FromHandle(h); var c = e.Current.ClassName;
        if (p != own && c != "Progman" && c != "Shell_TrayWnd" && c != "WorkerW" && !e.Current.BoundingRectangle.IsEmpty) all.Add(e); } catch (Exception) { } }
      return true; }, IntPtr.Zero);
    return all;
  }
  static List<AutomationElement> Windows() {
    var own = (uint)Process.GetCurrentProcess().Id; var open = new List<KeyValuePair<IntPtr, uint>>();
    EnumWindows(delegate(IntPtr h, IntPtr l) { uint p; if (IsWindowVisible(h)) { GetWindowThreadProcessId(h, out p); if (p != own) open.Add(new KeyValuePair<IntPtr, uint>(h, p)); } return true; }, IntPtr.Zero);
    if (!open.Exists(delegate(KeyValuePair<IntPtr, uint> w) { return w.Value == software; })) {
      software = 0;
      foreach (var w in open) try { var e = AutomationElement.FromHandle(w.Key).Current; if (e.FrameworkId == "WPF" && e.AutomationId == "myPage") software = w.Value; } catch (Exception) { }
      if (software == 0) foreach (var w in open) try { if (AutomationElement.FromHandle(w.Key).Current.FrameworkId == "WPF") software = w.Value; } catch (Exception) { }
    }
    var all = new List<AutomationElement>();
    foreach (var w in open) if (software != 0 && w.Value == software) try { all.Add(AutomationElement.FromHandle(w.Key)); } catch (ElementNotAvailableException) { }
    all.Reverse();
    return all;
  }
  static object Dump(bool any) {
    for (int attempt = 0; ; attempt++) {
      rows = new List<object>(); int i = 0;
      try { foreach (var w in any ? Dialogs() : Windows()) { Row(w.GetUpdatedCache(req), 0, i); i++; } return rows; }
      catch (Exception) { if (attempt == 4) throw; Thread.Sleep(120); }
    }
  }
  static ScrollPattern Page() {
    foreach (var w in Windows()) {
      var e = w.FindFirst(TreeScope.Descendants, new PropertyCondition(AutomationElement.AutomationIdProperty, "contentScroll"));
      if (e != null) return (ScrollPattern)e.GetCurrentPattern(ScrollPattern.Pattern);
    }
    return null;
  }
  static double Scroll(double percent) {
    var s = Page(); if (s == null || !s.Current.VerticallyScrollable) return 0;
    if (percent >= 0) {
      s.SetScrollPercent(ScrollPattern.NoScroll, Math.Min(100, percent));
      for (int i = 0; i < 40 && Math.Abs(s.Current.VerticalScrollPercent - Math.Min(100, percent)) > 0.5; i++) Thread.Sleep(50);
      Thread.Sleep(120);
    }
    return Round(s.Current.VerticalScrollPercent);
  }
  static object Focused() {
    object o; var e = AutomationElement.FocusedElement;
    if (e == null || !e.TryGetCurrentPattern(ValuePattern.Pattern, out o)) return null;
    var r = e.Current.BoundingRectangle;
    return new object[] { ((ValuePattern)o).Current.Value, (int)r.X, (int)r.Y, (int)r.Width, (int)r.Height };
  }
  static void Move(int x, int y) { SetCursorPos(x, y); Thread.Sleep(25); mouse_event(1, 1, 0, 0, UIntPtr.Zero); mouse_event(1, -1, 0, 0, UIntPtr.Zero); Thread.Sleep(35); }
  static void Click(int x, int y, int times) {
    Move(x, y);
    for (int i = 0; i < times; i++) { mouse_event(2, 0, 0, 0, UIntPtr.Zero); Thread.Sleep(35); mouse_event(4, 0, 0, 0, UIntPtr.Zero); Thread.Sleep(45); }
  }
  static void Drag(int x, int y, int dx, int dy) {
    Move(x, y); mouse_event(2, 0, 0, 0, UIntPtr.Zero); Thread.Sleep(60);
    for (int i = 1; i <= 10; i++) { SetCursorPos(x + dx * i / 10, y + dy * i / 10); mouse_event(1, 0, 0, 0, UIntPtr.Zero); Thread.Sleep(20); }
    Thread.Sleep(60); mouse_event(4, 0, 0, 0, UIntPtr.Zero);
  }
  static void Keys(System.Collections.ArrayList codes) {
    foreach (object c in codes) keybd_event((byte)(int)c, 0, 0, UIntPtr.Zero);
    Thread.Sleep(20);
    for (int i = codes.Count - 1; i >= 0; i--) keybd_event((byte)(int)codes[i], 0, 2, UIntPtr.Zero);
  }
  static void Type(string text) {
    foreach (char c in text) {
      var i = new INPUT[2]; i[0].type = i[1].type = 1; i[0].key.scan = i[1].key.scan = c; i[0].key.flags = 4; i[1].key.flags = 6;
      SendInput(2, i, Marshal.SizeOf(typeof(INPUT))); Thread.Sleep(8);
    }
  }
  static object Front() {
    var all = Windows(); if (all.Count == 0) return "none";
    var main = all.Find(delegate(AutomationElement w) { return w.Current.AutomationId == "myPage"; }) ?? all[0];
    var h = new IntPtr(main.Current.NativeWindowHandle);
    if (main.Current.AutomationId == "myPage") ShowWindow(h, 3);
    if (GetForegroundWindow() != h) { keybd_event(18, 0, 0, UIntPtr.Zero); SetForegroundWindow(h); keybd_event(18, 0, 2, UIntPtr.Zero); Thread.Sleep(300); }
    return main.Current.Name;
  }
  static object Do(Dictionary<string, object> q) {
    switch ((string)q["op"]) {
      case "dump": return Dump(q.ContainsKey("any"));
      case "scroll": return Scroll(Convert.ToDouble(q["to"]));
      case "focused": return Focused();
      case "click": Click((int)q["x"], (int)q["y"], q.ContainsKey("times") ? (int)q["times"] : 1); return true;
      case "drag": Drag((int)q["x"], (int)q["y"], (int)q["dx"], (int)q["dy"]); return true;
      case "keys": Keys((System.Collections.ArrayList)q["codes"]); return true;
      case "type": Type((string)q["text"]); return true;
      case "front": return Front();
      case "wheel": Move((int)q["x"], (int)q["y"]); for (int i = 0; i < Math.Abs((int)q["n"]); i++) { mouse_event(0x800, 0, 0, (int)q["n"] > 0 ? -120 : 120, UIntPtr.Zero); Thread.Sleep(30); } return true;
      case "move": Move((int)q["x"], (int)q["y"]); return true;
    }
    throw new ArgumentException("unknown op");
  }
  public static void Run(string token) {
    Thread.Sleep(300); var h = GetConsoleWindow(); ShowWindow(h, 6); ShowWindow(h, 0);
    Setup(); var listen = new TcpListener(IPAddress.Any, 2224); listen.Start();
    while (true) using (var client = listen.AcceptTcpClient()) {
      client.NoDelay = true;
      var utf = new UTF8Encoding(false); var reader = new StreamReader(client.GetStream(), utf); var writer = new StreamWriter(client.GetStream(), utf) { AutoFlush = true };
      try { string line; if (reader.ReadLine() == token) while ((line = reader.ReadLine()) != null) {
        var a = new Dictionary<string, object>();
        try { a["ok"] = Do(json.Deserialize<Dictionary<string, object>>(line)); } catch (Exception e) { a["error"] = e.GetType().Name + ": " + e.Message; }
        writer.WriteLine(json.Serialize(a));
      } } catch (IOException) { }
    }
  }
}
'@
Add-Type -TypeDefinition $code -ReferencedAssemblies UIAutomationClient, UIAutomationTypes, WindowsBase, System.Web.Extensions
if (-not (Get-NetFirewallRule -Name vocto-agent -ErrorAction SilentlyContinue)) {
  New-NetFirewallRule -Name vocto-agent -DisplayName 'Recorder (test guest)' -Direction Inbound -Protocol TCP -LocalPort 2224 -Action Allow | Out-Null
}
[Agent]::Run((Get-Content -Raw "$PSScriptRoot\agent.token").Trim())
