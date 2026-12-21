//go:build windows

package main

import (
	"log"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"unsafe"
)

var (
	user32   = syscall.NewLazyDLL("user32.dll")
	kernel32 = syscall.NewLazyDLL("kernel32.dll")
	shell32  = syscall.NewLazyDLL("shell32.dll")

	procRegisterClassExW     = user32.NewProc("RegisterClassExW")
	procCreateWindowExW      = user32.NewProc("CreateWindowExW")
	procDefWindowProcW       = user32.NewProc("DefWindowProcW")
	procDestroyWindow        = user32.NewProc("DestroyWindow")
	procGetMessageW          = user32.NewProc("GetMessageW")
	procTranslateMessage     = user32.NewProc("TranslateMessage")
	procDispatchMessageW     = user32.NewProc("DispatchMessageW")
	procPostMessageW         = user32.NewProc("PostMessageW")
	procPostQuitMessage      = user32.NewProc("PostQuitMessage")
	procRegisterWindowMsgW   = user32.NewProc("RegisterWindowMessageW")
	procCreatePopupMenu      = user32.NewProc("CreatePopupMenu")
	procAppendMenuW          = user32.NewProc("AppendMenuW")
	procSetMenuDefaultItem   = user32.NewProc("SetMenuDefaultItem")
	procTrackPopupMenu       = user32.NewProc("TrackPopupMenu")
	procDestroyMenu          = user32.NewProc("DestroyMenu")
	procGetCursorPos         = user32.NewProc("GetCursorPos")
	procSetForegroundWindow  = user32.NewProc("SetForegroundWindow")
	procLoadImageW           = user32.NewProc("LoadImageW")
	procLoadIconW            = user32.NewProc("LoadIconW")
	procDestroyIcon          = user32.NewProc("DestroyIcon")
	procGetSystemMetrics     = user32.NewProc("GetSystemMetrics")
	procGetModuleHandleW     = kernel32.NewProc("GetModuleHandleW")
	procShellNotifyIconW     = shell32.NewProc("Shell_NotifyIconW")
	procExtractIconExW       = shell32.NewProc("ExtractIconExW")
)

const (
	wmDestroy       = 0x0002
	wmClose         = 0x0010
	wmNull          = 0x0000
	wmContextMenu   = 0x007B
	wmLButtonUp     = 0x0202
	wmLButtonDblClk = 0x0203
	wmRButtonUp     = 0x0205
	wmApp           = 0x8000
	wmTrayCallback  = wmApp + 1
	wmTrayUpdateTip = wmApp + 2

	nimAdd    = 0x00000000
	nimModify = 0x00000001
	nimDelete = 0x00000002

	nifMessage = 0x00000001
	nifIcon    = 0x00000002
	nifTip     = 0x00000004

	imageIcon      = 1
	lrLoadFromFile = 0x00000010
	idiApplication = 32512
	smCxSmIcon     = 49
	smCySmIcon     = 50

	mfString    = 0x00000000
	mfGrayed    = 0x00000001
	mfSeparator = 0x00000800

	tpmRightButton = 0x0002
	tpmBottomAlign = 0x0020
	tpmLeftAlign   = 0x0000
	tpmReturnCmd   = 0x0100
	tpmNoNotify    = 0x0080

	wsOverlappedWindow = 0x00CF0000

	menuOpenUI    = 1001
	menuCloseUI   = 1002
	menuRestart   = 1003
	menuQuit      = 1004
	trayIconID    = 1
	trayClassName = "SonarLiteHostTrayClass"
)

type wndClassExW struct {
	CbSize        uint32
	Style         uint32
	LpfnWndProc   uintptr
	CbClsExtra    int32
	CbWndExtra    int32
	HInstance     uintptr
	HIcon         uintptr
	HCursor       uintptr
	HbrBackground uintptr
	LpszMenuName  *uint16
	LpszClassName *uint16
	HIconSm       uintptr
}

type point struct {
	X, Y int32
}

type winMsg struct {
	HWnd     uintptr
	Message  uint32
	WParam   uintptr
	LParam   uintptr
	Time     uint32
	Pt       point
	LPrivate uint32
}

type notifyIconData struct {
	CbSize           uint32
	HWnd             uintptr
	UID              uint32
	UFlags           uint32
	UCallbackMessage uint32
	HIcon            uintptr
	SzTip            [128]uint16
	DwState          uint32
	DwStateMask      uint32
	SzInfo           [256]uint16
	UVersion         uint32
	SzInfoTitle      [64]uint16
	DwInfoFlags      uint32
	GuidItem         [16]byte
	HBalloonIcon     uintptr
}

type trayController struct {
	host           *Host
	hwnd           uintptr
	hIcon          uintptr
	ownsIcon       bool
	taskbarCreated uint32
	mu             sync.Mutex
	done           chan struct{}
	ready          chan struct{}
}

func utf16Copy(dst []uint16, s string) {
	u, err := syscall.UTF16FromString(s)
	if err != nil {
		return
	}
	if len(u) > len(dst) {
		u = u[:len(dst)]
		u[len(u)-1] = 0
	}
	copy(dst, u)
}

func loadTrayIcon(clientExe, sonarExe string) (uintptr, bool) {
	cx, _, _ := procGetSystemMetrics.Call(smCxSmIcon)
	cy, _, _ := procGetSystemMetrics.Call(smCySmIcon)
	if cx == 0 {
		cx = 16
	}
	if cy == 0 {
		cy = 16
	}

	// 1) Official SteelSeries logo icon bundled with GG.
	ssLogo := filepath.Join(filepath.Dir(clientExe), "shared", "assets", "toastImages", "ss_logo.ico")
	if p, err := syscall.UTF16PtrFromString(ssLogo); err == nil {
		h, _, _ := procLoadImageW.Call(0, uintptr(unsafe.Pointer(p)), imageIcon, cx, cy, lrLoadFromFile)
		if h != 0 {
			return h, true
		}
	}

	// 2) Fallback: embedded small icon from Sonar or GGClient executable.
	for _, exe := range []string{sonarExe, clientExe} {
		if exe == "" {
			continue
		}
		if p, err := syscall.UTF16PtrFromString(exe); err == nil {
			var hSmall uintptr
			n, _, _ := procExtractIconExW.Call(uintptr(unsafe.Pointer(p)), 0, 0, uintptr(unsafe.Pointer(&hSmall)), 1)
			if n > 0 && hSmall != 0 {
				return hSmall, true
			}
		}
	}

	// 3) Fallback: standard system application icon.
	h, _, _ := procLoadIconW.Call(0, idiApplication)
	return h, false
}

func (t *trayController) tooltipText() string {
	_, ready := t.host.sonarMeta()
	if ready {
		return "SteelSeries Sonar Lite — готов"
	}
	return "SteelSeries Sonar Lite — запуск..."
}

func (t *trayController) addIcon() {
	var nid notifyIconData
	nid.CbSize = uint32(unsafe.Sizeof(nid))
	nid.HWnd = t.hwnd
	nid.UID = trayIconID
	nid.UFlags = nifMessage | nifIcon | nifTip
	nid.UCallbackMessage = wmTrayCallback
	nid.HIcon = t.hIcon
	utf16Copy(nid.SzTip[:], t.tooltipText())
	procShellNotifyIconW.Call(nimAdd, uintptr(unsafe.Pointer(&nid)))
}

func (t *trayController) updateTip() {
	if t.hwnd == 0 {
		return
	}
	var nid notifyIconData
	nid.CbSize = uint32(unsafe.Sizeof(nid))
	nid.HWnd = t.hwnd
	nid.UID = trayIconID
	nid.UFlags = nifTip
	utf16Copy(nid.SzTip[:], t.tooltipText())
	procShellNotifyIconW.Call(nimModify, uintptr(unsafe.Pointer(&nid)))
}

func (t *trayController) removeIcon() {
	if t.hwnd == 0 {
		return
	}
	var nid notifyIconData
	nid.CbSize = uint32(unsafe.Sizeof(nid))
	nid.HWnd = t.hwnd
	nid.UID = trayIconID
	procShellNotifyIconW.Call(nimDelete, uintptr(unsafe.Pointer(&nid)))
}

func appendMenuItem(menu uintptr, flags uintptr, id uintptr, label string) {
	p, err := syscall.UTF16PtrFromString(label)
	if err != nil {
		return
	}
	procAppendMenuW.Call(menu, flags, id, uintptr(unsafe.Pointer(p)))
}

func (t *trayController) showMenu() {
	menu, _, _ := procCreatePopupMenu.Call()
	if menu == 0 {
		return
	}
	defer procDestroyMenu.Call(menu)

	uiRunning := t.host.isUIRunning()
	appendMenuItem(menu, mfString, menuOpenUI, "Открыть Sonar")
	closeFlags := uintptr(mfString)
	if !uiRunning {
		closeFlags |= mfGrayed
	}
	appendMenuItem(menu, closeFlags, menuCloseUI, "Закрыть окно Sonar")
	procAppendMenuW.Call(menu, mfSeparator, 0, 0)
	appendMenuItem(menu, mfString, menuRestart, "Перезапустить Sonar")
	procAppendMenuW.Call(menu, mfSeparator, 0, 0)
	appendMenuItem(menu, mfString, menuQuit, "Выход")
	procSetMenuDefaultItem.Call(menu, menuOpenUI, 0)

	var pt point
	procGetCursorPos.Call(uintptr(unsafe.Pointer(&pt)))
	procSetForegroundWindow.Call(t.hwnd)

	cmd, _, _ := procTrackPopupMenu.Call(
		menu,
		tpmReturnCmd|tpmNoNotify|tpmRightButton|tpmLeftAlign|tpmBottomAlign,
		uintptr(pt.X),
		uintptr(pt.Y),
		0,
		t.hwnd,
		0,
	)
	procPostMessageW.Call(t.hwnd, wmNull, 0, 0)

	switch cmd {
	case menuOpenUI:
		go func() {
			if err := t.host.launchUI(); err != nil {
				log.Printf("[!] Tray UI launch failed: %v", err)
			}
		}()
	case menuCloseUI:
		go t.host.closeUI()
	case menuRestart:
		go t.host.restartSonarAsync()
	case menuQuit:
		go t.host.shutdown()
	}
}

func (t *trayController) requestTipUpdate() {
	t.mu.Lock()
	hwnd := t.hwnd
	t.mu.Unlock()
	if hwnd != 0 {
		procPostMessageW.Call(hwnd, wmTrayUpdateTip, 0, 0)
	}
}

func (t *trayController) stop() {
	t.mu.Lock()
	hwnd := t.hwnd
	t.mu.Unlock()
	if hwnd != 0 {
		procPostMessageW.Call(hwnd, wmClose, 0, 0)
	}
	<-t.done
}

func (h *Host) startTray() *trayController {
	t := &trayController{
		host:  h,
		done:  make(chan struct{}),
		ready: make(chan struct{}),
	}

	go func() {
		runtime.LockOSThread()
		defer runtime.UnlockOSThread()
		defer close(t.done)

		className, err := syscall.UTF16PtrFromString(trayClassName)
		if err != nil {
			close(t.ready)
			return
		}
		tbMsgName, _ := syscall.UTF16PtrFromString("TaskbarCreated")
		tbMsg, _, _ := procRegisterWindowMsgW.Call(uintptr(unsafe.Pointer(tbMsgName)))
		t.taskbarCreated = uint32(tbMsg)

		wndProc := syscall.NewCallback(func(hwnd, msg, wParam, lParam uintptr) uintptr {
			switch uint32(msg) {
			case wmTrayCallback:
				switch uint32(lParam & 0xFFFF) {
				case wmLButtonUp, wmLButtonDblClk:
					go func() {
						if err := t.host.launchUI(); err != nil {
							log.Printf("[!] Tray UI launch failed: %v", err)
						}
					}()
				case wmRButtonUp, wmContextMenu:
					t.showMenu()
				}
				return 0
			case wmTrayUpdateTip:
				t.updateTip()
				return 0
			case wmClose:
				t.removeIcon()
				procDestroyWindow.Call(hwnd)
				return 0
			case wmDestroy:
				t.removeIcon()
				t.mu.Lock()
				t.hwnd = 0
				t.mu.Unlock()
				procPostQuitMessage.Call(0)
				return 0
			}
			if t.taskbarCreated != 0 && uint32(msg) == t.taskbarCreated {
				t.addIcon()
				return 0
			}
			ret, _, _ := procDefWindowProcW.Call(hwnd, msg, wParam, lParam)
			return ret
		})

		hInst, _, _ := procGetModuleHandleW.Call(0)
		wc := wndClassExW{
			CbSize:        uint32(unsafe.Sizeof(wndClassExW{})),
			LpfnWndProc:   wndProc,
			HInstance:     hInst,
			LpszClassName: className,
		}
		procRegisterClassExW.Call(uintptr(unsafe.Pointer(&wc)))

		hwnd, _, err := procCreateWindowExW.Call(
			0,
			uintptr(unsafe.Pointer(className)),
			uintptr(unsafe.Pointer(className)),
			wsOverlappedWindow,
			0, 0, 0, 0,
			0, 0, hInst, 0,
		)
		if hwnd == 0 {
			log.Printf("[!] Failed to create tray window: %v", err)
			close(t.ready)
			return
		}

		icon, owns := loadTrayIcon(h.clientExe, h.sonarExe)
		t.mu.Lock()
		t.hwnd = hwnd
		t.hIcon = icon
		t.ownsIcon = owns
		t.mu.Unlock()

		t.addIcon()
		close(t.ready)

		var m winMsg
		for {
			r, _, _ := procGetMessageW.Call(uintptr(unsafe.Pointer(&m)), 0, 0, 0)
			if r == 0 || int32(r) == -1 {
				break
			}
			procTranslateMessage.Call(uintptr(unsafe.Pointer(&m)))
			procDispatchMessageW.Call(uintptr(unsafe.Pointer(&m)))
		}

		t.removeIcon()
		if t.ownsIcon && t.hIcon != 0 {
			procDestroyIcon.Call(t.hIcon)
			t.hIcon = 0
		}
	}()

	<-t.ready
	return t
}
