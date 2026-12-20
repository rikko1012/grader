"""Generate the native project deterministically with no third-party build utilities."""
from pathlib import Path
import sys,json,os,plistlib,hashlib
R=Path(__file__).resolve().parents[1]
app=R/'Grader'
A=app/'Assets.xcassets'
C=R/'PropGrader.xcodeproj'
C.mkdir(exist_ok=True)
scheme=C/'xcshareddata/xcschemes'
scheme.mkdir(parents=True,exist_ok=True)
def code(name):return hashlib.sha256(name.encode()).hexdigest()[:24].upper()
def plist(path,obj):path.write_bytes(plistlib.dumps(obj))
plist(app/'Info.plist',dict(CFBundleName='Prop Grader',CFBundleDisplayName='Prop Grader',CFBundleExecutable='$(EXECUTABLE_NAME)',CFBundleIdentifier='$(PRODUCT_BUNDLE_IDENTIFIER)',CFBundleInfoDictionaryVersion='6.0',CFBundleShortVersionString='$(MARKETING_VERSION)',CFBundleVersion='$(CURRENT_PROJECT_VERSION)',CFBundlePackageType='APPL',LSRequiresIPhoneOS=True,ITSAppUsesNonExemptEncryption=False,UILaunchScreen={},UIApplicationShortcutItems=[{"UIApplicationShortcutItemType":"com.propsgrader.ios."+code,"UIApplicationShortcutItemTitle":label,"UIApplicationShortcutItemIconSymbolName":symbol} for code,label,symbol in [("board","Board","rectangle.grid.1x2"),("slips","Auto-build","list.bullet.rectangle"),("edge","Edge","chart.line.uptrend.xyaxis"),("lab","Line Lab","chart.bar")]],UIApplicationSceneManifest={'UIApplicationSupportsMultipleScenes':False},UISupportedInterfaceOrientations=['UIInterfaceOrientationPortrait'],UIUserInterfaceStyle='Dark'))
plist(app/'PrivacyInfo.xcprivacy',dict(NSPrivacyTracking=False,NSPrivacyTrackingDomains=[],NSPrivacyAccessedAPITypes=[dict(NSPrivacyAccessedAPIType='NSPrivacyAccessedAPICategoryUserDefaults',NSPrivacyAccessedAPITypeReasons=['CA92.1'])],NSPrivacyCollectedDataTypes=[dict(NSPrivacyCollectedDataType='NSPrivacyCollectedDataType'+kind,NSPrivacyCollectedDataTypeLinked=True,NSPrivacyCollectedDataTypeTracking=False,NSPrivacyCollectedDataTypePurposes=['NSPrivacyCollectedDataTypePurposeAppFunctionality']) for kind in ('UserID','Name','EmailAddress','PurchaseHistory','OtherUserContent','ProductInteraction')]))
info={'author':'xcode','version':1}
(A/'Contents.json').write_text(json.dumps({'info':info},indent=2)+'\n')
(A/'AppIcon.appiconset'/'Contents.json').write_text(json.dumps(dict(images=[{'filename':'AppIcon.png','idiom':'universal','platform':'ios','size':'1024x1024'}],info=info),indent=2)+'\n')
files={p.name:'sourcecode.swift' for p in sorted(app.glob('*.swift'))}
files.update({'Assets.xcassets':'folder.assetcatalog','PrivacyInfo.xcprivacy':'text.xml','Info.plist':'text.plist.xml'})
records=[]
def val(i):
 if isinstance(i,dict):return '{\n'+''.join(f'{k} = {val(v)};\n' for k,v in i.items())+'}'
 if isinstance(i,list):return '('+''.join(val(x)+',' for x in i)+')'
 if isinstance(i,int):return str(i)
 return json.dumps(i)
def add(id,t,**fields):
 records.append(f'{code(id)} = {val({"isa":t,**fields})};')
 return code(id)
for f,t in files.items():
 ref=add(f,'PBXFileReference',lastKnownFileType=t,path=f,sourceTree='<group>')
 if f!='Info.plist':add('build'+f,'PBXBuildFile',fileRef=ref)
prod=add('binary','PBXFileReference',explicitFileType='wrapper.application',includeInIndex=0,path='PropGrader.app',sourceTree='BUILT_PRODUCTS_DIR')
group=add('app','PBXGroup',children=list(map(code,files)),path="Grader",sourceTree='<group>')
products=add('products','PBXGroup',children=[prod],name='Products',sourceTree='<group>')
root=add('root','PBXGroup',children=[group,products],sourceTree='<group>')
def phase(id,typ,items):return add(id,'PBX'+typ+'BuildPhase',buildActionMask=2147483647,files=[code('build'+name) for name in items],runOnlyForDeploymentPostprocessing=0)
phases=[phase('sources','Sources',[f for f in files if f.endswith('.swift')]),phase('frameworks','Frameworks',[]),phase('resources','Resources',['Assets.xcassets','PrivacyInfo.xcprivacy'])]
target_settings=dict(ASSETCATALOG_COMPILER_APPICON_NAME='AppIcon',CODE_SIGN_STYLE='Automatic',CURRENT_PROJECT_VERSION='2',GENERATE_INFOPLIST_FILE='NO',INFOPLIST_FILE='Grader/Info.plist',MARKETING_VERSION='1.0',PRODUCT_BUNDLE_IDENTIFIER='com.propsgrader.ios',PRODUCT_NAME='PropGrader',SUPPORTED_PLATFORMS='iphoneos iphonesimulator',SUPPORTS_MACCATALYST='NO',TARGETED_DEVICE_FAMILY='1',SWIFT_EMIT_LOC_STRINGS='YES',ENABLE_PREVIEWS='YES',LD_RUNPATH_SEARCH_PATHS=['$(inherited)','@executable_path/Frameworks'])
for group in ['proj','target']:
 cfgs=[]
 for name in ['Debug','Release']:
  settings=dict(CLANG_ENABLE_MODULES='YES',CLANG_ENABLE_OBJC_ARC='YES',ENABLE_USER_SCRIPT_SANDBOXING='YES',IPHONEOS_DEPLOYMENT_TARGET='17.0',SDKROOT='iphoneos',SWIFT_VERSION='5.0',SWIFT_OPTIMIZATION_LEVEL='-Onone' if name=='Debug'else '-O',DEBUG_INFORMATION_FORMAT='dwarf' if name=='Debug' else 'dwarf-with-dsym',SWIFT_ACTIVE_COMPILATION_CONDITIONS='DEBUG' if name=='Debug'else '',ONLY_ACTIVE_ARCH='YES'if name=='Debug'else 'NO')
  cfgs.append(add(group+name,'XCBuildConfiguration',buildSettings=target_settings if group=='target' else settings,name=name))
 add(group+'list','XCConfigurationList',buildConfigurations=cfgs,defaultConfigurationIsVisible=0,defaultConfigurationName='Release')
target=add('target','PBXNativeTarget',buildConfigurationList=code('targetlist'),buildPhases=phases,buildRules=[],dependencies=[],name='PropGrader',productName='PropGrader',productReference=prod,productType='com.apple.product-type.application')
proj=add('project','PBXProject',attributes={'LastUpgradeCheck':'2600','BuildIndependentTargetsInParallel':'YES'},buildConfigurationList=code('projlist'),compatibilityVersion='Xcode 14.0',developmentRegion='en',hasScannedForEncodings=0,knownRegions=['en','Base'],mainGroup=root,productRefGroup=products,projectDirPath='',projectRoot='',targets=[target])
(C/'project.pbxproj').write_text('// !$*UTF8*$!\n{\narchiveVersion = 1; classes = {}; objectVersion = 56;\nobjects = {\n'+'\n'.join(records)+'\n}; rootObject = '+proj+';\n}\n')
ref=f'<BuildableReference BuildableIdentifier="primary" BlueprintIdentifier="{target}" BuildableName="PropGrader.app" BlueprintName="PropGrader" ReferencedContainer="container:PropGrader.xcodeproj"/>'
(scheme/'PropGrader.xcscheme').write_text(f'''<?xml version="1.0" encoding="UTF-8"?>
<Scheme LastUpgradeVersion="2600" version="1.7">
 <BuildAction parallelizeBuildables="YES" buildImplicitDependencies="YES">
  <BuildActionEntries><BuildActionEntry buildForTesting="YES" buildForRunning="YES" buildForProfiling="YES" buildForArchiving="YES" buildForAnalyzing="YES">{ref}</BuildActionEntry></BuildActionEntries>
 </BuildAction>
 <TestAction buildConfiguration="Debug" selectedDebuggerIdentifier="Xcode.DebuggerFoundation.Debugger.LLDB" selectedLauncherIdentifier="Xcode.DebuggerFoundation.Launcher.LLDB" shouldUseLaunchSchemeArgsEnv="YES"><Testables/></TestAction>
 <LaunchAction buildConfiguration="Debug" selectedDebuggerIdentifier="Xcode.DebuggerFoundation.Debugger.LLDB" selectedLauncherIdentifier="Xcode.DebuggerFoundation.Launcher.LLDB" launchStyle="0" useCustomWorkingDirectory="NO" ignoresPersistentStateOnLaunch="NO" debugDocumentVersioning="YES" debugServiceExtension="internal" allowLocationSimulation="YES"><BuildableProductRunnable runnableDebuggingMode="0">{ref}</BuildableProductRunnable></LaunchAction>
 <ProfileAction buildConfiguration="Release" shouldUseLaunchSchemeArgsEnv="YES" savedToolIdentifier="" useCustomWorkingDirectory="NO" debugDocumentVersioning="YES"><BuildableProductRunnable runnableDebuggingMode="0">{ref}</BuildableProductRunnable></ProfileAction>
 <AnalyzeAction buildConfiguration="Debug"/>
 <ArchiveAction buildConfiguration="Release" revealArchiveInOrganizer="YES"/>
</Scheme>
''')
