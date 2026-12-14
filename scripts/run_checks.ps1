$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

function Assert-LastExitCode([string]$step) {
    if ($LASTEXITCODE -ne 0) {
        throw "$step basarisiz oldu (exit code: $LASTEXITCODE)"
    }
}

$pythonFiles = @(
    "functions\utils.py",
    "functions\solve_strategy.py",
    "functions\solver_models.py",
    "functions\preflight_analyzer.py",
    "functions\planlayici.py",
    "functions\parsers.py",
    "functions\ortools_solver.py",
    "functions\main.py",
    "functions\kapasite.py",
    "functions\http_helpers.py",
    "functions\hedef_hesaplayici.py",
    "functions\gun_iskelet_planlayici.py",
    "functions\firestore_logger.py",
    "functions\excel_export.py",
    "functions\hedef_teshis.py",
    "functions\kadro_portal.py",
    "functions\_smoke_test.py",
    "functions\_regression_test.py",
    "functions\_portal_test.py",
    "functions\_diagnostics_test.py",
    "scripts\verify_schedule.py"
)

Write-Host "[1/7] Python derleme kontrolu"
python -m py_compile @pythonFiles
Assert-LastExitCode "Python derleme kontrolu"

Write-Host "[2/7] Solver smoke test"
python functions\_smoke_test.py
Assert-LastExitCode "Solver smoke test"

Write-Host "[3/7] Regression ve tanilama testleri"
python functions\_regression_test.py
Assert-LastExitCode "Regression test"
python functions\_diagnostics_test.py
Assert-LastExitCode "Tanilama testleri"
python tests\test_target_exceptions.py
Assert-LastExitCode "Hedef istisna testleri"

Write-Host "[4/7] Mazeret portali testi"
python functions\_portal_test.py
Assert-LastExitCode "Mazeret portali testi"

Write-Host "[5/7] Python birim testleri"
python -m unittest discover -s tests -v
Assert-LastExitCode "Python birim testleri"

Write-Host "[6/7] Frontend ve config testleri"
npm test
Assert-LastExitCode "Frontend ve config testleri"

Write-Host "[7/7] Git diff whitespace kontrolu"
git diff --check
Assert-LastExitCode "Git diff whitespace kontrolu"

Write-Host "Tum kontroller gecti."
