"""Explicit readable-netlist binding for externally owned Vivado sessions."""
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlparse, unquote

_runtime_identity = None


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(4 << 20), b''): h.update(block)
    return h.hexdigest()


def read_design(design_class, dcp_path):
    if os.environ.get('PACT_RW_NO_VIVADO') != '1':
        return design_class.readCheckpoint(str(dcp_path))
    from VivadoMCP import session_transport
    session_transport.verify(300)
    # A binary EDIF must never cause RapidWright to launch a helper Vivado.
    design_class.setAutoGenerateReadableEdif(False)
    manifest = json.loads(Path(os.environ['PACT_RW_BINDING']).read_text())
    if sha256(dcp_path) != manifest['dcpSha256']:
        raise RuntimeError('No readable-netlist binding for this exact checkpoint; helper disabled')
    edif = Path(manifest['edifPath']).resolve(strict=True)
    if sha256(edif) != manifest['edifSha256']:
        raise RuntimeError('Readable netlist binding changed')
    with edif.open('rb') as f:
        if b'(edif' not in f.read(512).lower():
            raise RuntimeError('Bound netlist is not readable EDIF')
    design = design_class.readCheckpoint(str(dcp_path), str(edif))
    if sha256(edif) != manifest['edifSha256']:
        raise RuntimeError('Readable netlist changed during load')
    return design


def initialize_bound_runtime():
    """Use the pinned standalone classes via JPype; no pip auto-start or tool lookup."""
    global _runtime_identity
    from VivadoMCP import session_transport
    session_transport.verify(300)
    manifest = json.loads(Path(os.environ['PACT_RW_BINDING']).read_text())
    jar = Path(manifest['jarPath']).resolve(strict=True)
    if sha256(jar) != manifest['jarSha256']:
        raise RuntimeError('Pinned RapidWright JAR changed')
    import jpype
    import jpype.imports
    identity = (str(jar), manifest['jarSha256'], os.environ['PACT_RW_JVM'])
    if jpype.isJVMStarted() and _runtime_identity != identity:
        raise RuntimeError('Unowned or mismatched JVM already running; refusing runtime pin claim')
    if not jpype.isJVMStarted():
        jpype.startJVM(os.environ['PACT_RW_JVM'], '-Xmx4g', '-XX:ActiveProcessorCount=2',
                      '-Djava.util.concurrent.ForkJoinPool.common.parallelism=2',
                      classpath=[str(jar)])
    from com.xilinx.rapidwright.design import Design
    from com.xilinx.rapidwright.device import Device
    from java.lang import System, Runtime
    origin = str(Design.class_.getProtectionDomain().getCodeSource().getLocation())
    if Path(unquote(urlparse(origin).path)).resolve() != jar:
        raise RuntimeError('Actual RapidWright class origin differs from pinned JAR')
    _runtime_identity = identity
    Design.setAutoGenerateReadableEdif(False)
    return {'javaVersion':str(System.getProperty('java.version')),
            'javaHome':str(System.getProperty('java.home')), 'classOrigin':origin,
            'actualHeapMaxBytes':int(Runtime.getRuntime().maxMemory()),
            'actualProcessors':int(Runtime.getRuntime().availableProcessors()),
            'status':'success','rapidwright_version':str(Device.RAPIDWRIGHT_VERSION),
            'standalone_jar':str(jar),'helper_vivado_disabled':True,'heapLimitGiB':4,'activeProcessors':2}
