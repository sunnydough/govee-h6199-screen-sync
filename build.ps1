$ErrorActionPreference = "Stop"

Push-Location $PSScriptRoot
try {
    python h6199_service.py --self-test
    python test_frontend_contract.py
    python -m PyInstaller --noconfirm --clean H6199Studio.spec
}
finally {
    Pop-Location
}
