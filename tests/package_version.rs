use std::process::Command;

#[cfg(windows)]
#[test]
fn windows_entry_uses_the_gui_subsystem() {
    let executable = std::fs::read(env!("CARGO_BIN_EXE_harbor-workspace")).unwrap();
    let pe_header = u32::from_le_bytes(executable[0x3c..0x40].try_into().unwrap()) as usize;
    assert_eq!(&executable[pe_header..pe_header + 4], b"PE\0\0");
    let subsystem = pe_header + 24 + 68;
    assert_eq!(
        u16::from_le_bytes(executable[subsystem..subsystem + 2].try_into().unwrap()),
        2,
        "Windows must launch TermCraft as a GUI application"
    );
}

#[test]
fn packaged_entry_reports_compiled_version_without_workspace_or_display() {
    let scratch = tempfile::tempdir().unwrap();
    let invoke = |args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_harbor-workspace"))
            .args(args)
            .current_dir(scratch.path())
            .env("HOME", scratch.path())
            .env("XDG_CONFIG_HOME", scratch.path())
            .env("LOCALAPPDATA", scratch.path())
            .env("APPDATA", scratch.path())
            .env_remove("DISPLAY")
            .env_remove("WAYLAND_DISPLAY")
            .output()
            .unwrap()
    };
    let output = invoke(&["--version"]);
    assert!(output.status.success(), "{output:?}");
    assert_eq!(
        String::from_utf8(output.stdout).unwrap().trim_end(),
        concat!("TermCraft ", env!("CARGO_PKG_VERSION"))
    );
    for args in [
        vec!["--version", "--help"],
        vec!["--data-dir", ".", "--version"],
        vec!["--version", "--version"],
    ] {
        assert_eq!(invoke(&args).status.code(), Some(2), "{args:?}");
    }
    assert_eq!(scratch.path().read_dir().unwrap().count(), 0);
}
