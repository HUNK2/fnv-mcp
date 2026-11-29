"""Engine facts the live fnv_* tools rely on: addresses, offsets and names, each with its evidence.

The engine companion hard-codes no addresses; the bridge sends them. Entries cite the decompilation
(file and the proven function that uses them) and, where they agree, xNVSE or JIP LN source.
Run fnv_engine_facts to see them with their proof status from the engine map.
"""

FACTS = {
    # Console output capture: PrintToConsole (0x00703C00, proven) prints only when the console is active
    # or the "verbose messages" byte is set (toggled by the vanilla Verbose command, Cmd_Verbose_Execute
    # 0x005B6F10 -> FUN_005b6f60/70, decomp tesscriptfunctions.cpp). xNVSE's IsConsoleMode reads the
    # console-visible byte that the main loop sets from IsConsoleVisible (decomp main.cpp, 0x011DEA2E).
    'verbose_print_flag': {'address': 0x011F158C, 'size': 1,
                           'evidence': 'decomp tesscriptfunctions.cpp FUN_005b6f60/FUN_005b6f70, read by PrintToConsole 0x00703C00'},
    'console_visible_flag': {'address': 0x011DEA2E, 'size': 1,
                             'evidence': 'decomp main.cpp (set from IsConsoleVisible each frame); xNVSE GameAPI.cpp IsConsoleMode'},
    # Object layouts (decomp headers, offsets checked by the decomp build; JIP LN GameObjects.h agrees).
    'TESForm.typeID': {'offset': 0x04, 'evidence': 'decomp include/TESForm.h m_ucFormType (checked)'},
    'TESForm.flags': {'offset': 0x08, 'evidence': 'decomp include/TESForm.h m_uiFormFlags (checked)'},
    'TESForm.refID': {'offset': 0x0C, 'evidence': 'decomp include/TESForm.h iFormID (checked)'},
    'TESObjectREFR.extraList': {'offset': 0x44, 'evidence': 'decomp TESObjectREFR m_kExtraDataCollection (checked)'},
    'BaseExtraList.head': {'offset': 0x04, 'evidence': 'decomp include/BaseExtraList.h pHead (checked)'},
    'BSExtraData.type': {'offset': 0x04, 'evidence': 'decomp include/BSExtraData.h m_ucExtraDataType (checked)'},
    'BSExtraData.next': {'offset': 0x08, 'evidence': 'decomp include/BSExtraData.h pNext (checked)'},
    'MobileObject.baseProcess': {'offset': 0x68, 'evidence': 'decomp include/MobileObject.h m_pBaseProcess (checked)'},
    'BaseProcess.processType': {'offset': 0x28, 'evidence': 'decomp include/BaseProcess.h m_eProcessType (checked)'},
    'Actor.magicTarget': {'offset': 0x94, 'evidence': 'Actor bases MobileObject 0x88 + MagicCaster 0xC (decomp sizes, checked); JIP GameObjects.h magicTarget // 094'},
    'MagicTarget.GetEffectList': {'vtableSlot': 2, 'evidence': 'JIP LN GameObjects.h MagicTarget /*008*/ GetEffectList'},
    'TESQuest.script': {'offset': 0x18 + 0x04, 'evidence': 'decomp TESQuest tESScriptableFormComponent at 0x18; TESScriptableForm script pointer at +4'},
    'TESQuest.stages': {'offset': 0x44, 'evidence': 'decomp include/TESQuest.h m_kStageList (checked)'},
    'TESQuest.objectives': {'offset': 0x4C, 'evidence': 'decomp include/TESQuest.h m_kObjectives (checked)'},
    'TESQuest.locals': {'offset': 0x5C, 'evidence': 'decomp include/TESQuest.h m_pScriptLocals (checked)'},
    'Script.variables': {'offset': 0x4C, 'evidence': 'decomp Script m_kVariableList (after m_kReferencedObjectList 0x44)'},
    'ScriptLocals.variables': {'offset': 0x0C, 'evidence': 'decomp ScriptLocals m_pVariableList (checked)'},
}


# Saves, scripts and cells (TOOL-BUILD-PLAN task 4: fnv_script_instances why, fnv_test_save gate, fnv_cell_grid
# reset and stream, fnv_form pending, fnv_save_inspect check). proof: the fnvsym status of the function the fact comes
# from (proofs/verified.csv); live: 'pending' until the check list bridge/docs/history/livecheck-nt-saves-cells.md
# has been run in the game. Every fact here is read only, except Cmd_ResetInterior (fnv_cell_grid reset force).
def _fact(proof, evidence, **where):
    return {**where, 'proof': proof, 'live': 'pending', 'evidence': evidence}


FACTS.update({
    # fnv_script_instances why: the gates TES::RunScripts walks
    'TES::RunScripts': _fact('proven', 'decomp tes.cpp 0x00455490: returns at once when busy or Script::GetProcessScripts '
                             'is false; runs enabled quests, then the interior or each attached grid cell, then the player',
                             address=0x00455490),
    'Script::GetProcessScripts.flag': _fact('proven', 'byte read by Script::GetProcessScripts 0x005AC740 (ToggleScripts, '
                                            'fnv_script_debug freeze)', address=0x0118C685, size=1),
    'TESQuest.flags.enabled': _fact('proven', 'bit 0 of the quest flags byte, TESQuest::SetEnabled 0x0060C9C0',
                                    offset=0x3C),
    'Script.header.dataSize': _fact('proven', 'Script::Run 0x005AC1E0 returns false when header dataSize <= 4 '
                                    '(header at +0x18, dataSize at +0x8)', offset=0x20),
    'Script.header.isQuest': _fact('proven', 'Script::Run 0x005AC1E0: quest scripts count down the delay',
                                   offset=0x28, size=1),
    'Script.delayLeft': _fact('proven', 'Script::Run 0x005AC1E0: a quest script waits while this float is above 0',
                              offset=0x38),
    'TESObjectCELL.loadedData.scriptedRefs': _fact('proven', 'TESObjectCELL::RunScripts 0x0054C740 walks the list at '
                                                   'loaded data (+0xC4) +0x4C', offset=0xC4, listOffset=0x4C),
    'TESObjectCELL.RunScripts.3dOrDisabled': _fact('proven', 'TESObjectCELL::RunScripts 0x0054C740 runs a ref only '
                                                   'when Get3D 0x0043FCD0 (renderState +0x64, node +0x14) or '
                                                   'GetDisabled 0x00440DA0 (flag 0x800) is true', renderState=0x64,
                                                   node=0x14),
    'TESObjectREFR.parentCell': _fact('xNVSE layout', 'xNVSE GameObjects.h TESObjectREFR parentCell +0x40 (read; '
                                      'GetParentCell agrees)', offset=0x40),
    'TESObjectCELL.IsAttached': _fact('proven', 'TESObjectCELL::IsAttached 0x00450FF0: state byte +0x26 == 6; '
                                      'TES::RunScripts runs only attached grid cells', offset=0x26),
    'TESObjectREFR::RunScript': _fact('proven', 'decomp 0x00565870: nothing for a deleted ref (flag 0x20) or one with '
                                      'no base (+0x20); actors with a log date, process level 0 and no 3D are '
                                      'skipped; needs ExtraScript (0x0D, ExtraDataList::GetScript 0x00418800)',
                                      address=0x00565870),
    # fnv_test_save gate: TESSaveLoadGame::GetSavingAllowed 0x008616F0 (proven), condition by condition
    'TESSaveLoadGame::GetSavingAllowed': _fact('proven', 'decomp tessaveloadgame.cpp: life state 1 or 2, under AI '
                                               'control, start menu flag 1, then top menu and menu mode type must be '
                                               '0 or 3', address=0x008616F0),
    'Actor.lifeState': _fact('proven', 'Actor::GetLifeState 0x004F8960 returns the dword at +0x108', offset=0x108),
    'PlayerCharacter.underAIControl': _fact('proven', 'PlayerCharacter::GetUnderAIControl 0x0093A740 ORs the bytes '
                                            '+0x798..+0x79B', offset=0x798, size=4),
    'StartMenu.flags': _fact('probable', 'StartMenu::PauseMenuIsActive 0x004A4040 (probable) tests flag 1 of the '
                             'StartMenu singleton (IsFlagSet 0x004A4080 proven; uiFlags +0x1A8 by static assert)',
                             address=0x011DAAC0, offset=0x1A8),
    'InterfaceManager.enterStack': _fact('probable', 'Interface::GetTopMenuID 0x007023C0 and GetMenuModeType '
                                         '0x00702640 (probable): when the byte at the manager +0 is set, the top '
                                         'entry and entry 0 of the 10-entry stack at +0x114',
                                         address=0x011D8A80, offset=0x114),
    # fnv_cell_grid reset: TESObjectCELL::HandleExpiredReferences 0x0054DF30 (proven)
    'TESObjectCELL::HandleExpiredReferences': _fact('proven', 'decomp tesobjectcell_iso_variant.cpp: detach 0 = no '
                                                    'reset, 0xFFFFFFFF = forced, else hours since detach > '
                                                    'iHoursToRespawnCell; with a zone, ShouldReset and the zone '
                                                    'reset stamp decide', address=0x0054DF30),
    'TESObjectCELL.extraList': _fact('proven', 'GetDetachTime 0x00546AF0 and GetEncounterZone 0x00546C20 read the '
                                     "cell's extra list (xNVSE TESObjectCELL extraDataList +0x28)", offset=0x28),
    'ExtraDetachTime.hours': _fact('proven', 'ExtraDataList getter 0x00421820: type 0x0B, value at +0x0C',
                                   offset=0x0C),
    'iHoursToRespawnCell': _fact('proven', 'TESObjectCELL::GetHoursToRespawnCell 0x00526100 reads this setting '
                                 '(value at +4)', address=0x011CA160),
    'TESObjectCELL.worldspace': _fact('proven', 'TESWorldSpace::GetEncounterZone 0x00458400 reads the worldspace '
                                      'zone at +0xD0; the cell worldspace pointer is at +0xC0 (xNVSE)', offset=0xC0,
                                      zoneOffset=0xD0),
    'BGSEncounterZone': _fact('proven', 'ShouldReset 0x005262A0, QNeverReset 0x00526320 (+0x1E bit 0), level +0x2C '
                              '(u16), SetDetachTime 0x00526070 (+0x20), SetAttachTime 0x005260A0 (+0x24, reset stamp '
                              '+0x28); default zone NoZoneZone at 0x011C9520', address=0x011C9520),
    'Cmd_ResetInterior_Execute': _fact('proven', 'decomp 0x005D24A0: SetDetachTime(-1, false) on the cell argument',
                                       address=0x005D24A0),
    # fnv_cell_grid stream
    'ExteriorCellLoaderTask': _fact('class proven', 'GetDescription 0x00527DF0 prints "ExteriorCellLoaderTask for '
                                    'cell ( %i, %i )" from the load data at +0x1C; Run 0x00527CB0 (proven); load '
                                    'data x, y, worldspace +8, cell +0xC, loaded byte +0x10 (LoadCellData 0x00528620, '
                                    'probable); task state +0x0C (RunQueuedTask 0x00528870, decomp name)',
                                    offset=0x1C),
    # fnv_form pending and fnv_save_inspect check
    'BGSSaveLoadGame.formChanges': _fact('decomp name', 'g_BGSSaveLoadGame 0x011DDF38, m_pFormChangesMap at +0 '
                                         '(NiTPointerMap<formID, FormChangeRecord*>: hash size +4, buckets +8, count '
                                         '+0xC; flags at record +0); ContainsChangeFlags 0x00845720, ShouldSaveForm '
                                         '0x0084A620 (decomp names)', address=0x011DDF38),
    'ScriptLocals::LoadGame': _fact('proven', 'decomp 0x005A9950: reads (index, value) pairs and calls SetVariable '
                                    'by index (bit 31 = reference), so saved values follow the index, not the name',
                                    address=0x005A9950),
})

# The functions the tools' own watch hooks sit on (fnv_deep.WATCHES: script profile, script trace, damage log), by
# address, so they work from a plain engine map without the fnvsym proof table (decision D2). Each was proven in the
# fnvsym table and checked live; the hook still checks the prologue bytes against the running game before patching.
# A function a caller names (fnv_trace, fnv_hook_set...) still needs a proven name or allow_unproven.
WATCH_TARGETS = {
    'Script::Run': 0x005AC1E0,
    'Script::RunScriptEffectStart': 0x005AC340,
    'Script::RunScriptEffectFinish': 0x005AC380,
    'Script::RunScriptEffectUpdate': 0x005AC3C0,
    'ScriptRunner::EvaluateLine': 0x005E1550,
    'Actor::DamageHealthAndFatigue': 0x0089D6F0,
}

# FNV script names of the 77 actor values in code order (decomp src/fallout_shared/actorvalue.cpp,
# RegisterActorValue calls; "SleepDeprevation" is the game's own spelling).
ACTOR_VALUES = (
    'Aggression Confidence Energy Responsibility Mood Strength Perception Endurance Charisma Intelligence Agility '
    'Luck ActionPoints CarryWeight CritChance HealRate Health MeleeDamage DamageResist PoisonResist RadResist '
    'SpeedMult Fatigue Karma XP PerceptionCondition EnduranceCondition LeftAttackCondition RightAttackCondition '
    'LeftMobilityCondition RightMobilityCondition BrainCondition Barter BigGuns EnergyWeapons Explosives Lockpick '
    'Medicine MeleeWeapons Repair Science Guns Sneak Speech Survival Unarmed InventoryWeight Paralysis Invisibility '
    'Chameleon NightEye Turbo FireResist WaterBreathing RadiationRads BloodyMess UnarmedDamage Assistance '
    'ElectricResist FrostResist EnergyResist EmpResist Variable01 Variable02 Variable03 Variable04 Variable05 '
    'Variable06 Variable07 Variable08 Variable09 Variable10 IgnoreCrippledLimbs Dehydration Hunger '
    'SleepDeprevation DamageThreshold').split()
SPECIAL = ACTOR_VALUES[5:12]
SKILLS = ACTOR_VALUES[32:46]

# Extra data type ids (xNVSE GameExtraData.h ExtraDataType).
EXTRA_TYPES = dict((int(k, 16), v) for k, v in (item.split(':') for item in (
    '0x01:Havok 0x02:Cell3D 0x03:CellWaterType 0x04:RegionList 0x05:SeenData 0x07:CellMusicType 0x08:CellClimate '
    '0x09:ProcessMiddleLow 0x0A:CellCanopyShadowMask 0x0B:DetachTime 0x0C:PersistentCell 0x0D:Script 0x0E:Action '
    '0x0F:StartingPosition 0x10:Anim 0x12:UsedMarkers 0x13:DistantData 0x14:RagdollData 0x15:ContainerChanges '
    '0x16:Worn 0x17:WornLeft 0x18:PackageStartLocation 0x19:Package 0x1A:TrespassPackage 0x1B:RunOncePacks '
    '0x1C:ReferencePointer 0x1D:Follower 0x1E:LevCreaModifier 0x1F:Ghost 0x20:OriginalReference 0x21:Ownership '
    '0x22:Global 0x23:Rank 0x24:Count 0x25:Health 0x26:Uses 0x27:TimeLeft 0x28:Charge 0x29:Light 0x2A:Lock '
    '0x2B:Teleport 0x2C:MapMarker 0x2E:LeveledCreature 0x2F:LeveledItem 0x30:Scale 0x31:Seed '
    '0x32:NonActorMagicCaster 0x33:NonActorMagicTarget 0x35:PlayerCrimeList 0x37:EnableStateParent '
    '0x38:EnableStateChildren 0x39:ItemDropper 0x3A:DroppedItemList 0x3B:RandomTeleportMarker '
    '0x3C:MerchantContainer 0x3D:SavedHavokData 0x3E:CannotWear 0x3F:Poison 0x40:Unk040 0x41:LastFinishedSequence '
    '0x42:SavedAnimation 0x43:NorthRotation 0x44:XTarget 0x45:FriendHits 0x46:HeadingTarget 0x48:RefractionProperty '
    '0x49:StartingWorldOrCell 0x4A:Hotkey 0x4C:EditorRefMovedData 0x4D:InfoGeneralTopic 0x4E:HasNoRumors 0x4F:Sound '
    '0x50:TerminalState 0x51:LinkedRef 0x52:LinkedRefChildren 0x53:ActivateRef 0x54:ActivateRefChildren '
    '0x55:TalkingActor 0x56:ObjectHealth 0x57:DecalRefs 0x59:CellImageSpace 0x5A:NavMeshPortal 0x5B:ModelSwap '
    '0x5C:Radius 0x5D:Radiation 0x5E:FactionChanges 0x5F:DismemberedLimbs 0x61:MultiBound 0x62:MultiBoundData '
    '0x63:MultiBoundRef 0x65:ReflectedRefs 0x66:ReflectorRefs 0x67:EmittanceSource 0x68:RadioData 0x69:CombatStyle '
    '0x6B:Primitive 0x6C:OpenCloseActivateRef 0x6D:AnimNoteReciever 0x6E:Ammo 0x6F:PatrolRefData 0x70:PackageData '
    '0x71:OcclusionPlane 0x72:CollisionData 0x73:SayTopicInfoOnceADay 0x74:EncounterZone 0x75:SayToTopicInfo '
    '0x76:OcclusionPlaneRefData 0x77:PortalRefData 0x78:Portal 0x79:Room 0x7A:HealthPerc 0x7B:RoomRefData '
    '0x7C:GuardedRefData 0x7D:CreatureAwakeSound 0x7E:WaterZoneMap 0x80:IgnoredBySandbox 0x81:CellAcousticSpace '
    '0x82:ReservedMarkers 0x83:WeaponIdleSound 0x84:WaterLightRefs 0x85:LitWaterRefs 0x86:WeaponAttackSound '
    '0x87:ActivateLoopSound 0x88:PatrolRefInUseData 0x89:AshPileRef 0x8A:CreatureMovementSound '
    '0x8B:FollowerSwimBreadcrumbs 0x8D:WeaponModFlags 0x92:SpecialRenderFlags').split()))

# How to decode the first field (at +0x0C) of common extra data (xNVSE GameExtraData.h layouts).
EXTRA_FIELDS = {
    0x0D: ('script', 'ptr'), 0x1C: ('reference', 'form'), 0x20: ('original', 'form'), 0x21: ('owner', 'form'),
    0x22: ('global', 'form'), 0x23: ('rank', 'i32'), 0x24: ('count', 'u16'), 0x25: ('health', 'f32'),
    0x26: ('uses', 'u32'), 0x27: ('timeLeft', 'f32'), 0x28: ('charge', 'f32'), 0x2A: ('lockData', 'ptr'),
    0x2B: ('teleportData', 'ptr'), 0x2E: ('leveledBase', 'form'), 0x2F: ('leveledItem', 'form'), 0x30: ('scale', 'f32'),
    0x37: ('enableParent', 'form'), 0x3F: ('poison', 'form'), 0x51: ('linkedRef', 'form'), 0x53: ('activateRef', 'ptr'),
    0x56: ('health', 'f32'), 0x5C: ('radius', 'f32'), 0x5D: ('radiation', 'f32'), 0x6E: ('ammo', 'form'),
    0x74: ('encounterZone', 'form'), 0x7A: ('healthPercent', 'f32'),
}

# Form flags (TESForm m_uiFormFlags) that matter for tests; xNVSE GameForms.h kFormFlags_*.
FORM_FLAGS = {0x20: 'deleted', 0x40: 'castShadows', 0x400: 'persistent', 0x800: 'initiallyDisabled',
              0x1000: 'ignored', 0x4000: 'temporary', 0x10000: 'visibleWhenDistant', 0x20000: 'destroyed'}

# Game control codes (JIP LN GameOSDepend.h ControlCode) used by fnv_input with xNVSE GetControl.
CONTROLS = {'forward': 0, 'backward': 1, 'left': 2, 'right': 3, 'attack': 4, 'activate': 5, 'aim': 6,
            'ready': 7, 'sneak': 8, 'run': 9, 'always_run': 10, 'auto_move': 11, 'jump': 12, 'pov': 13,
            'pipboy': 14, 'wait': 15, 'vats': 16, 'hotkey1': 17, 'ammo_swap': 18, 'quicksave': 25,
            'quickload': 26, 'grab': 27}

# Script block types: g_scriptBlocks (decomp tesscriptrunmanager.cpp), a ScriptFunctionInfo[38] table at
# 0x0118E2F0 (0x28 bytes each, name pointer first; the console command table follows at 0x0118E8E0). Names read
# from the exe. ScriptRunner::EvaluateLine reads the block id as the short at the BEGIN statement's data offset.
SCRIPT_BLOCKS_ADDRESS = 0x0118E2F0
SCRIPT_BLOCKS = (
    'GameMode', 'MenuMode', 'OnActivate', 'OnAdd', 'OnEquip', 'OnUnequip', 'OnDrop', 'SayToDone', 'OnHit',
    'OnHitWith', 'OnDeath', 'OnMurder', 'OnCombatEnd', 'Unused', 'Unused2', 'OnPackageStart', 'OnPackageDone',
    'ScriptEffectStart', 'ScriptEffectFinish', 'ScriptEffectUpdate', 'OnPackageChange', 'OnLoad', 'OnMagicEffectHit',
    'OnSell', 'OnTrigger', 'OnStartCombat', 'OnTriggerEnter', 'OnTriggerLeave', 'OnActorEquip', 'OnActorUnequip',
    'OnReset', 'OnOpen', 'OnClose', 'OnGrab', 'OnRelease', 'OnDestructionStageChange', 'OnFire', 'OnNPCActivate')
