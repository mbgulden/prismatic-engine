#!/usr/bin/env python3
"""
Parity Gate: Critical Surface Verification with Sampled Long Tail

Extends the existing page-gate live-verify path with:
- Critical surface checks (home, pricing, auth, API, checkout)
- External HTTPS verification (never localhost)
- Sampled long tail with deterministic seed
- Signed deploy-proof JSON output
- Flake handling: retry once with both results logged

Exit codes:
0 = all critical surfaces pass (long tail may warn)
1 = critical surface failure (blocks rollout)
2 = invalid input or configuration
"""

import json
import hashlib
import random
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple


class ParityGate:
    def __init__(self, lane: str, sitemap_path: str, sample_n: int = 10, seed: int = 12345):
        self.lane = lane
        self.sitemap_path = sitemap_path
        self.sample_n = sample_n
        self.seed = seed
        
        # Critical surface patterns per lane
        self.critical_patterns = {
            "active-oahu-tours": [
                r"^/$",  # home
                r"/pricing",
                r"/book",
                r"/tours",
                r"/contact",
            ],
            "beyondsaas": [
                r"^/$",
                r"/pricing",
                r"/services",
                r"/contact",
            ],
            "sentinelitad": [
                r"^/$",
                r"/pricing",
                r"/services",
                r"/contact",
            ],
            "humandesignengine": [
                r"^/$",
                r"/pricing",
                r"/api",
                r"/dashboard",
            ],
        }
        
        if lane not in self.critical_patterns:
            print(f"ERROR: Unknown lane '{lane}'", file=sys.stderr)
            sys.exit(2)
        
        self.patterns = self.critical_patterns[lane]
        
    def extract_urls(self) -> List[str]:
        """Extract all URLs from sitemap.xml"""
        sitemap = Path(self.sitemap_path)
        if not sitemap.exists():
            print(f"ERROR: Sitemap not found: {self.sitemap_path}", file=sys.stderr)
            sys.exit(2)
        
        content = sitemap.read_text()
        urls = []
        
        # Simple XML parsing for <loc> tags
        import re
        loc_matches = re.findall(r'<loc>([^<]+)</loc>', content)
        urls.extend(loc_matches)
        
        print(f"Extracted {len(urls)} URLs from {self.sitemap_path}")
        return urls
    
    def classify_urls(self, urls: List[str]) -> Tuple[List[str], List[str]]:
        """Split URLs into critical and long tail"""
        import re
        
        critical = []
        long_tail = []
        
        for url in urls:
            # Extract path from URL
            parsed = urllib.parse.urlparse(url)
            path = parsed.path
            
            is_critical = False
            for pattern in self.patterns:
                if re.search(pattern, path):
                    is_critical = True
                    break
            
            if is_critical:
                critical.append(url)
            else:
                long_tail.append(url)
        
        print(f"Critical surfaces: {len(critical)}")
        print(f"Long tail: {len(long_tail)}")
        
        return critical, long_tail
    
    def sample_long_tail(self, long_tail: List[str]) -> List[str]:
        """Deterministic sample of long tail URLs"""
        if not long_tail:
            return []
        
        random.seed(self.seed)
        sample_size = min(self.sample_n, len(long_tail))
        sample = random.sample(long_tail, sample_size)
        
        print(f"Sampled {sample_size} long tail URLs (n={sample_size}, seed={self.seed})")
        return sample
    
    def check_url(self, url: str, retry: bool = True) -> Tuple[bool, int, str, List[Dict]]:
        """
        Check a single URL via external HTTPS.
        
        Returns:
            (passed, status_code, body_snippet, attempt_log)
        """
        attempts = []
        
        for attempt in range(2 if retry else 1):
            attempt_num = attempt + 1
            timestamp = datetime.utcnow().isoformat()
            
            try:
                # External HTTPS check (never localhost)
                if not url.startswith("https://"):
                    print(f"WARNING: Non-HTTPS URL skipped: {url}", file=sys.stderr)
                    attempts.append({
                        "attempt": attempt_num,
                        "timestamp": timestamp,
                        "status": "skipped",
                        "reason": "non-https"
                    })
                    return False, 0, "", attempts
                
                req = urllib.request.Request(url, headers={'User-Agent': 'ParityGate/1.0'})
                with urllib.request.urlopen(req, timeout=10) as response:
                    status = response.getcode()
                    body = response.read(1024).decode('utf-8', errors='ignore')
                    
                    passed = status == 200
                    
                    attempts.append({
                        "attempt": attempt_num,
                        "timestamp": timestamp,
                        "status": status,
                        "passed": passed,
                        "body_snippet": body[:200]
                    })
                    
                    if passed:
                        return True, status, body[:200], attempts
                    elif attempt == 0 and retry:
                        print(f"  Attempt {attempt_num} failed (status {status}), retrying...", file=sys.stderr)
                        time.sleep(1)
                        continue
                    else:
                        return False, status, body[:200], attempts
                        
            except urllib.error.HTTPError as e:
                attempts.append({
                    "attempt": attempt_num,
                    "timestamp": timestamp,
                    "status": e.code,
                    "passed": False,
                    "error": str(e)
                })
                
                if attempt == 0 and retry:
                    print(f"  Attempt {attempt_num} failed (HTTP {e.code}), retrying...", file=sys.stderr)
                    time.sleep(1)
                    continue
                else:
                    return False, e.code, "", attempts
                    
            except Exception as e:
                attempts.append({
                    "attempt": attempt_num,
                    "timestamp": timestamp,
                    "status": 0,
                    "passed": False,
                    "error": str(e)
                })
                
                if attempt == 0 and retry:
                    print(f"  Attempt {attempt_num} failed ({type(e).__name__}), retrying...", file=sys.stderr)
                    time.sleep(1)
                    continue
                else:
                    return False, 0, "", attempts
        
        return False, 0, "", attempts
    
    def run(self) -> Dict:
        """Run the parity gate check"""
        print(f"=== Parity Gate: {self.lane} ===")
        print(f"Sitemap: {self.sitemap_path}")
        print(f"Sample: n={self.sample_n}, seed={self.seed}")
        print()
        
        # Extract and classify URLs
        urls = self.extract_urls()
        critical, long_tail = self.classify_urls(urls)
        sampled = self.sample_long_tail(long_tail)
        
        # Check critical surfaces (must pass)
        print("\n--- Critical Surface Checks ---")
        critical_passed = 0
        critical_failed = 0
        critical_results = []
        
        for url in critical:
            print(f"Checking critical: {url}")
            passed, status, snippet, attempts = self.check_url(url)
            
            result = {
                "url": url,
                "passed": passed,
                "status": status,
                "attempts": attempts
            }
            critical_results.append(result)
            
            if passed:
                critical_passed += 1
                print(f"  ✓ PASS ({status})")
            else:
                critical_failed += 1
                print(f"  ✗ FAIL ({status})")
        
        # Check sampled long tail (may warn)
        print("\n--- Long Tail Sample Checks ---")
        longtail_passed = 0
        longtail_failed = 0
        longtail_results = []
        
        for url in sampled:
            print(f"Checking sample: {url}")
            passed, status, snippet, attempts = self.check_url(url)
            
            result = {
                "url": url,
                "passed": passed,
                "status": status,
                "attempts": attempts
            }
            longtail_results.append(result)
            
            if passed:
                longtail_passed += 1
                print(f"  ✓ PASS ({status})")
            else:
                longtail_failed += 1
                print(f"  ⚠ FAIL ({status})")
        
        # Build deploy proof
        proof = {
            "lane": self.lane,
            "timestamp": datetime.utcnow().isoformat(),
            "sitemap_path": self.sitemap_path,
            "sampling": {
                "n": self.sample_n,
                "seed": self.seed,
                "sample_size": len(sampled)
            },
            "critical": {
                "total": len(critical),
                "passed": critical_passed,
                "failed": critical_failed,
                "results": critical_results
            },
            "longtail": {
                "total": len(long_tail),
                "sampled": len(sampled),
                "passed": longtail_passed,
                "failed": longtail_failed,
                "results": longtail_results
            },
            "verdict": "PASS" if critical_failed == 0 else "FAIL",
            "drift_rate": longtail_failed / len(sampled) if sampled else 0.0
        }
        
        # Hash the proof for signing
        proof_json = json.dumps(proof, sort_keys=True)
        proof["proof_hash"] = hashlib.sha256(proof_json.encode()).hexdigest()
        
        print(f"\n=== Verdict: {proof['verdict']} ===")
        print(f"Critical: {critical_passed}/{len(critical)} passed")
        print(f"Long tail sample: {longtail_passed}/{len(sampled)} passed")
        print(f"Drift rate: {proof['drift_rate']:.2%}")
        print(f"Proof hash: {proof['proof_hash'][:16]}...")
        
        return proof


def main():
    if len(sys.argv) < 3:
        print("Usage: parity_gate.py <lane> <sitemap_path> [sample_n] [seed]", file=sys.stderr)
        sys.exit(2)
    
    lane = sys.argv[1]
    sitemap_path = sys.argv[2]
    sample_n = int(sys.argv[3]) if len(sys.argv) > 3 else 10
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 12345
    
    gate = ParityGate(lane, sitemap_path, sample_n, seed)
    proof = gate.run()
    
    # Write proof to file
    proof_path = f"deploy-proof-{lane}-{datetime.utcnow().strftime('%Y%m%d-%H%M%S')}.json"
    Path(proof_path).write_text(json.dumps(proof, indent=2))
    print(f"\nDeploy proof written to: {proof_path}")
    
    # Exit code: 0 if critical passed, 1 if any critical failed
    sys.exit(0 if proof["verdict"] == "PASS" else 1)


if __name__ == "__main__":
    main()