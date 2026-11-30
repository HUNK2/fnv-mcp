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
# Live check 2026-11-30 (docs/history/livecheck-nt-saves-cells.md; report live-4-report.md): Goodsprings, Doc
# Mitchell's house, Vault 3 and a test plugin. A fact the check could not reach stays 'pending' with the reason.
_SAVES_CELLS_LIVE = {
    'TES::RunScripts': '2026-11-30 passed: why named the right gate for a running quest, a stopped quest, frozen '
                       'scripts, a ref in an unattached cell and a disabled ref',
    'Script::GetProcessScripts.flag': '2026-11-30 passed: fnv_script_debug freeze set the byte 1 -> 0; why named it',
    'TESQuest.flags.enabled': '2026-11-30 passed: a stopped quest failed the quest-running gate, a running one passed; '
                              'bit 0x10 changes at run time (SetStartsEnabled 0x0060CD00), so the plugin diff masks it',
    'Script.header.dataSize': '2026-11-30 passed: the compiled-code gate passed on HelloQuest and the test quest, which ran',
    'Script.header.isQuest': '2026-11-30 passed: read set on the quest scripts checked (HelloQuest, test quest)',
    'Script.delayLeft': '2026-11-30 passed: the delay gate read a small float on running quests and passed',
    'TESObjectCELL.loadedData.scriptedRefs': '2026-11-30 passed: scripted refs of the loaded cell were found in '
                                             'the list; an unloaded cell had no loaded data',
    'TESObjectCELL.RunScripts.3dOrDisabled': '2026-11-30 passed: a disabled ref still ran Script::Run about once a '
                                             'frame (fnv_script_profile), as the gate says',
    'TESObjectREFR.parentCell': '2026-11-30 passed: why gave the same cell as fnv_ref for the refs checked',
    'TESObjectCELL.IsAttached': '2026-11-30 passed: state 6 on the current cell and attached grid cells; a ref left '
                                'in an unloaded interior failed this gate first',
    'TESObjectREFR::RunScript': 'pending (2026-11-30: the actor branch was not reached; a dead actor in an unloaded '
                                'cell failed the attached-cell gate first)',
    'TESSaveLoadGame::GetSavingAllowed': '2026-11-30 passed: dialogue (1009), VATS (1056), a message box (1001) and '
                                         'dying refused with the right condition; the pause menu and combat let the '
                                         'save through, as in the decomp',
    'Actor.lifeState': '2026-11-30 passed: 0 in play; 1 while the player was dying, and the save was refused',
    'PlayerCharacter.underAIControl': 'pending (2026-11-30: read 0 only; tc does not exist in FNV, so no AI-control '
                                      'state was made)',
    'StartMenu.flags': '2026-11-30 passed: flag 1 set only while the pause menu (1013) was open; the save went through',
    'InterfaceManager.enterStack': '2026-11-30 passed: top menu 1009, 1056, 1001 and 1013 read from the stack while '
                                   'each menu was open, 0 in game mode',
    'TESObjectCELL::HandleExpiredReferences': '2026-11-30 passed: a trace returned true for 00103DF9 on the next '
                                              'attach after force; actors, doors and respawning containers reset, '
                                              'items moved by hand are not put back',
    'TESObjectCELL.extraList': '2026-11-30 passed: detach time and encounter zone read for Doc Mitchell\'s house and '
                               'Vault 3',
    'ExtraDetachTime.hours': '2026-11-30 passed: 133 after leaving the house, 4294967295 after force, back to 133 '
                             'after undo',
    'iHoursToRespawnCell': '2026-11-30 passed: 72 read; the reset verdicts used it (97 hours past -> resets)',
    'TESObjectCELL.worldspace': 'pending (2026-11-30: the worldspace pointer read right, but no zone was found on '
                                'WastelandNV, so +0xD0 was only read as null)',
    'BGSEncounterZone': '2026-11-30 passed: Vault3Zone reported never resets and why named the zone rule',
    'Cmd_ResetInterior_Execute': '2026-11-30 passed: force wrote 0xFFFFFFFF (the value ResetInterior '
                                 'writes); HandleExpiredReferences reset the cell on the next attach',
    'ExteriorCellLoaderTask': 'pending (2026-11-30: no task was seen in the pool during exterior travel; the '
                              'task state +0x0C was never read)',
    'BGSSaveLoadGame.formChanges': '2026-11-30 passed: a moved ref showed change flag 0x2 live and the same flag in '
                                   'the save written after',
    'ScriptLocals::LoadGame': '2026-11-30 passed: with inserted declared before a, the saved a (7.5) loaded into '
                              'inserted and the saved b (2.25) into a, as check predicted',
}
for _name, _text in _SAVES_CELLS_LIVE.items():
    FACTS[_name]['live'] = _text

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


# ---- TOOL-BUILD-PLAN task 7 (fnv_physics collide, world, water, ragdoll; fnv_havok.py). 'proof' is the fnvsym
# status (verified.csv) or where a layout comes from; 'live' is the result of the batch's live check
# (bridge/docs/history/livecheck-nt-physics.md, run 2026-11-30).
FACTS.update({
    'physics.collide_rule': {
        'address': 0x00C84740, 'proof': 'decomp name only (FUN_00c84740, staging/blk_00c80000_o2.cpp); rule read '
        'from its disassembly',
        'live': ('2026-11-30 passed: 368 ordered info pairs (clutter, statics, live and dead biped bodies, '
                 'char-controller capsules, phantoms, synthetic trigger, layer 40, linked, no-collision infos), '
                 'Python rule = engine call 0x00C84740 in every case; collide engineCheck agrees on 4 ref pairs'),
        'evidence': "bhkCollisionFilter pair rule, cdecl (infoA, infoB) -> byte; reached from the filter's "
                    'collidable-pair slot 0x00C84880 (slot 1 of vtable 0x010C3C0C, the +0x8 sub-object of '
                    'bhkCollisionFilter 0x010C3C18). Not symmetric: evaluated in both orders. Called only behind '
                    'allow_unproven (an act call: engine_control full), guarded.'},
    'physics.group_filter_rule': {
        'address': 0x00E48830, 'proof': 'decomp name only (hkpGroupFilter::ShouldCollide, '
        'havok/physics/collide/filter/group/hkpgroupfilter.cpp)',
        'live': ('2026-11-30 not reached: every world seen (2 interiors, the Mojave exterior) holds a '
                 'bhkCollisionFilter; the fallback stays unchecked'),
        'evidence': 'thiscall (hkBool* out, infoA, infoB), ret 0xC; masks at filter +0x34 (Havok 7.1 reflection). '
                    'Used only when a world holds a plain hkpGroupFilter; the game worlds hold a bhkCollisionFilter.'},
    'physics.layer_masks': {'address': 0x01267F20, 'proof': 'disassembly of 0x00C84740 (uint64 per layer)',
                            'live': ('2026-11-30 passed: read live, rule agrees with the engine; not symmetric: '
                                     'row/column 37 (line of sight) against 5, 14, 16, 29, 30, 32, 35, 36 differs by '
                                     'order'), 'evidence': 'row = layer of A, bit = layer of B'},
    'physics.part_masks': {'address': 0x01268078, 'proof': 'disassembly of 0x00C84740 (uint32[32])',
                           'live': ('2026-11-30 passed: read live, symmetric; biped and dead-biped pairs of one ragdoll'
                                    ' agree with the engine'),
                           'evidence': 'row = part of A, bit = part of B (biped bodies)'},
    'physics.filter_info_bits': {'proof': 'proven CFilter::GetLayer 0x0043B4D0 (& 0x7F), GetPart 0x004D9DA0 '
                                 '(>> 8 & 0x1F), GetGroup 0x004A3A20 (>> 16)',
                                     'live': ('2026-11-30 passed: ashtray 0x00E2000A props, floor 0x01510001 static, '
                                              'Doc Mitchell bodies 0x015Fpp08 biped then 0x015Fpp1D dead biped; 0x4000 '
                                              'and 0x8000 checked against the engine'),
                                 'evidence': 'flags 0x4000 (no collision) and 0x8000 (linked) from 0x00C84740'},
    'physics.hkpWorldObject.filterInfo': {'offset': 0x2C, 'proof': 'Havok 7.1 reflection (collidable +0x10, broad '
                                          'phase handle +0x14, filter data +0x8); proven getter 0x0043B540',
                                          'live': ('2026-11-30 passed: bodies and phantoms give their layer and group '
                                                   '(char controller 30, camera 35, actor zone 22) and the engine '
                                                   'agrees on them'), 'evidence': 'include/havok/hkpWorldObject.h'},
    'physics.hkpWorld.collisionFilter': {'offset': 0x7C, 'proof': 'Havok 7.1 reflection; JIP havok.h agrees',
                                         'live': ('2026-11-30 passed: bhkCollisionFilter in GSDocMitchellHouse, '
                                                  'LakeMeadCaveINT and the Mojave exterior'),
                                         'evidence': 'class bhkCollisionFilter (RTTI)'},
    'physics.GetbhkWorld': {'address': 0x004543C0, 'proof': 'proven TESObjectCELL::GetbhkWorld',
        'live': ('2026-11-30 passed: interior 0x18122E80, exterior 0x186951F0 (a bhkWorldM), another interior '
                 '0x206594B0'),
                            'evidence': 'thiscall on the cell (ref +0x40); interior: ExtraHavok, else the exterior world'},
    'physics.bhkWorld.collisionEnabled': {'offset': 0x15, 'proof': 'setter 0x00454380 body (its name '
                                          'bhkWorld::SetEnabled is rejected); JIP bCollisionEnabled',
                                          'live': ('2026-11-30 passed: tcl makes it false (and the world stops '
                                                   'stepping), tcl again true'), 'evidence': 'byte'},
    'physics.hkpWorld.fields': {'proof': 'Havok 7.1 reflection (include/havok/hkpWorld.h)',
        'live': ('2026-11-30 passed: gravity -98.1 Havok (-686.6 game units), 404 entities and 14 phantoms indoors, '
                 '2057 entities outdoors; islands change as a corpse falls'),
                                'evidence': 'simulation +0x08, gravity +0x10, fixed island +0x20, islands +0x28/+0x34, '
                                            'pending +0x8C, queued +0x90, critical locks +0x94, locked +0xBC, want '
                                            'deactivation +0xD5, phantoms +0x110'},
    'physics.hkpSimulation.time': {'offset': 0x14, 'proof': 'Havok 7.1 reflection (hkpSimulation.h)',
                                   'live': ('2026-11-30 passed: moves while running; still while paused (fnv_time '
                                            'pause), in a message box, and with tcl'),
                                   'evidence': 'two floats; they change while the world steps'},
    'physics.island.entities': {'offset': 0x48, 'proof': 'JIP havok.h hkpSimulationIsland rigidBodies (no reflection '
                                'entry)',
                                    'live': ('2026-11-30 passed: the active island of a falling corpse holds its 18 '
                                             'bodies'), 'evidence': 'hkArray of entities'},
    'physics.GetWaterHeight': {'address': 0x0045CBC0, 'proof': 'proven TES::GetWaterHeight',
        'live': ('2026-11-30 passed: Lake Las Vegas surface 3000 by ref and by position, LakeMeadCaveINT 1064, none '
                 'indoors in GSDocMitchellHouse and on loaded Goodsprings land; a point in an unloaded exterior cell '
                 'gets the worldspace default (-2300 there)'),
                               'evidence': 'thiscall on *g_TES (the TES* held at 0x011DEA10) with (NiPoint3*, cell or 0), ret 8, float; '
                                           '-FLT_MAX (0x01015F5C) means no water'},
    'physics.cell.hasWater': {'offset': 0x24, 'proof': 'proven TESObjectCELL::HasWater 0x004518E0 (mask 2)',
                              'live': ('2026-11-30 passed: true in Lake Las Vegas and LakeMeadCaveINT, false in '
                                       'GSDocMitchellHouse; water forms 0017B612 and 001009CA'),
                              'evidence': 'cell extra list at +0x28 (GetbhkWorld); water form: '
                                                             'extra type 3 +0x0C (proven GetWaterType 0x0041E130)'},
    'physics.ref.water': {'proof': 'proven GetRelevantWaterHeight 0x0057B0A0 (+0x64 -> +8); QUnderwater 0x0057B200 '
                          '(probable: +0x64 -> +4); Actor::IsSwimming 0x005A2030 (+0x14D, isSwimmingFlag); swimming = '
                          'controller state +0x3F0 == 5 (process +0x138)',
                              'live': ('2026-11-30 passed with a change: underwater count 18 and height 3000 under the '
                                       'lake, 0 at the surface; camera byte true under water, false above; +0x14D '
                                       '(IsSwimming) is 0 for the swimming player (console IsSwimming 0, '
                                       'IsPlayerSwimming 1), so swimming now comes from the controller state 5'),
                          'evidence': 'camera under water: byte 0x011C7A59 (proven getter 0x004E2180)'},
    'physics.Actor.ragdollController': {'offset': 0xAC, 'proof': 'proven Actor::UpdateRagdollAnimation 0x00888970 '
                                        'body; CommonLibNV Actor.h and xNVSE agree',
                                            'live': ('2026-11-30 passed: Doc Mitchell and the player, class '
                                                     'bhkRagdollController'),
                                        'evidence': 'bhkRagdollController (vtable 0x010C4DDC)'},
    'physics.bhkRagdollController.fields': {
        'proof': 'CommonLibNV bhkRagdollController.h; +0x48 also in the class-proven 0x00C7D030 body; IK getters '
        'proven (0x005BA540 +0xB1, 0x005BA360 +0x21D, 0x005BA180 +0x220)',
            'live': ("2026-11-30 partly: instance +0x48 (RTTI hkaRagdollInstance), group +0x5C (= the bodies' group: "
                     '351 Doc, 9 player), ragdoll anim +0x41 true alive, false dead; +0x40 stayed 0 on a falling '
                     'corpse, so it is not reported'),
        'evidence': 'update type +0x0C, +0x40 (CommonLibNV "fully dynamic"; not reported), ragdoll anim +0x41, ease out +0x43, instance +0x48 '
                    '(checked by RTTI before use), group +0x5C'},
    'physics.hkaRagdollInstance': {'proof': 'Havok 7.1 reflection (hkaRagdollInstance.h, hkaSkeleton.h)',
                                   'live': ('2026-11-30 passed: 18 bodies, 17 constraints, bone names Bip01 ... per '
                                            'body'), 'evidence': 'bodies +0x08, constraints +0x14, bone map +0x20, '
                                                                  'skeleton +0x2C (bones +0x18, 8 bytes each)'},
    'physics.constraint_limits': {'proof': 'Havok 7.1 reflection (hkpConstraintInstance, hkpRagdollConstraintData, '
                                  'atom headers); the hinge limit atom: +0xC0 seen live, type id 14 checked, else a scan',
                                  'live': ('2026-11-30 passed: twist/cone/plane on 9 ragdoll constraints (cone min is '
                                           "Havok's -100 rad: reported null); hinge atom at +0xC0 on all 8 hinges of a "
                                           'live and a dead Doc Mitchell (knees -50..87.3, ankles -34.1..3.6, elbows '
                                           '-130..0, wrists -35..45); the game wraps most in '
                                           'ahkpMalleableConstraintData'),
                                  'evidence': 'instance data +0x0C, entities +0x14/+0x18, name +0x28; ragdoll atoms '
                                              '+0x10: twist +0xEC (type 15), cone +0x100 and plane +0x114 (type 16), '
                                              'min +8, max +0xC radians'},
    'physics.hkpRigidBody.fields': {'proof': 'Havok 7.1 reflection; motion type +0xE8 and velocity +0x1B0 as used by '
                                    'fnv_physics body',
                                        'live': ('2026-11-30 passed: world +0x08 (sameWorld true), name +0x74 = bone '
                                                 'name, motion +0xE8 keyframed alive, sphere/box inertia dead; speed 0 '
                                                 'still, up to 88 falling'), 'evidence': 'world +0x08, name +0x74'},
})

# Tool build task 6 (gameplay AI, fnv_gameplay.py). Proof is the fnvsym verified.csv status of the address (proven,
# probable, class proven, or decomp name only); layouts cite the decomp header or CommonLibNV (refs/commonlibnv). None
# was checked in the running game when written: live 'pending' until docs/history/livecheck-nt-gameplay.md is run.
# Functions with a decomp name only are hooked to observe or not used; nothing calls them.
GAMEPLAY_FACTS = {
    'MagicTarget::AddActiveEffect': {
        'address': 0x00823210, 'proof': 'decomp name', 'use': 'hook (observe)',
        'live': ("checked 2026-11-30: hooked in Doc Mitchell's house; a stimpak gave added rows (target, caster "
                 'player), BarkScorpionPoison on Doc with PoisonResist 100 gave 3 refused rows and with 0 three '
                 'added; rows in frame order'),
        'evidence': 'decomp magictarget.cpp: refusal branches FULLY RESISTED, hostile, Invalid Target; thiscall '
                    '(caster, item, effect) -> bool'},
    'MagicTarget::StackActiveEffect': {
        'address': 0x00824C00, 'proof': 'decomp name', 'use': 'hook (observe)',
        'live': ('checked 2026-11-30: called after AddActiveEffect for each stimpak and poison effect (not stacked '
                 'rows); never called for the fully resisted cast'),
        'evidence': 'decomp magictarget.cpp: thiscall (item, caster, effect) -> bool stacked'},
    'ActiveEffect.layout': {
        'offset': 0x00, 'proof': 'CommonLibNV',
        'live': ('checked 2026-11-30: snapshot magnitude/duration (stimpak 6/6 and 7/6, poison 5/30, 2/30) equal '
                 'fnv_effects ref=; spell type +0x2C potion 7, poison 5; the item argument is a MagicItem subobject '
                 '(named through RTTI subobjectOffset)'),
        'evidence': 'ActiveEffect.h: spell +0x08, effect item +0x0C, magnitude +0x1C, duration +0x20, caster +0x28, '
                    'spell type +0x2C, source +0x3C'},
    'EffectSetting.flags': {
        'offset': 0x58, 'proof': 'CommonLibNV',
        'live': ('checked 2026-11-30: Poison 00031851 hostile with resist PoisonResist; ReducePerception not hostile.'
                 ' A poison item is resisted by PoisonResist on every effect (actor GetEffectiveness 0x008C40E0, '
                 'actor value 19)'),
        'evidence': 'EffectSetting.h data +0x58 (bit 0 hostile), resist actor value +0x68; EffectItem setting +0x14'},
    'TESDataHandler.reputations': {
        'offset': 0x90, 'proof': 'CommonLibNV',
        'live': ('checked 2026-11-30: 13 TESReputation rows, skipped 0 (RepNVPrimm ... RepNVPowderGanger)'),
        'evidence': 'TESDataHandler.h listReputations +0x90, listChallenges +0x98 (its quests +0x118 agree with '
                    'fnv_agent)'},
    'TESReputation.values': {
        'offset': 0x40, 'proof': 'proven readers',
        'live': ('checked 2026-11-30: fame +0x44 = GetReputation <rep> 1, infamy +0x48 = GetReputation <rep> 0 (NCR '
                 '30/10, Primm 0/30, Boomers 50/50, Goodsprings 7, Freeside 20); maximum +0x40 (NCR 80)'),
        'evidence': 'maximum +0x40, fame +0x44, infamy +0x48: GetPositiveRatio 0x00616A20 and GetNegativeRatio '
                    '0x00616A40 (proven)'},
    'TESReputation::GetReputationLevel': {
        'address': 0x00616950, 'proof': 'proven', 'use': 'none (its rule is re-done in Python)',
        'live': ('checked 2026-11-30: the Python rule equals fnv_engine_call 0x00616950 (kind 1 fame, 0 infamy) for 5'
                 ' factions x 2 kinds, and the Pip-Boy titles (Accepted x3, Vilified, Wild Child); settings +4 = '
                 '0.15, 0.5, 1.0'),
        'evidence': 'rank 0..3 from value / maximum against the settings 0x011CBA7C, 0x011CBC70, 0x011CBD68 (value '
                    '+4, FUN_00403e20); fnvsym review:community-42'},
    'TESChallenge.progress': {
        'offset': 0x6C, 'proof': 'proven reader',
        'live': ('checked 2026-11-30: 184 challenges; after kills Kaboom 0->2, Animal Control 0->2, Lord Death 1->3 '
                 '(= GetPCMiscStat Total Things Killed 3); completed false = GetChallengeCompleted 0 (no completed '
                 'one reached). Types 12 (craft) and 13 (scripted, 50 DLC challenges) exist'),
        'evidence': 'data +0x54 (type, threshold, flags, interval), progress +0x6C, flags +0x70 bit 2 completed '
                    '(TESChallenge::GetCompleted 0x005A6150 proven)'},
    'MiscStats.table': {
        'address': 0x011C6D50, 'proof': 'decomp',
        'live': ('checked 2026-11-30: 43 names from the game table (Health From Stimpaks, capital F, differs from the'
                 ' fallback list); Stimpaks Taken 1, Health From Stimpaks 39, Creatures Killed 2, Total Things Killed'
                 ' 3 equal GetPCMiscStat'),
        'evidence': 'MiscStat*[43], value at +4 (AddMiscStat 0x004D5E10); names char*[43] at 0x01189280 '
                    '(FindMiscStatIndex 0x004D5EB0, probable)'},
    'ProcessLists.crimeLists': {
        'address': 0x011E0E80 + 0x44, 'proof': 'proven walkers',
        'live': ('checked 2026-11-30: two steal crimes appeared in list 0 after an owned stimpak was activated by the'
                 ' player in view of Doc Mitchell'),
        'evidence': 'm_pkCrimeLists[5] (decomp static assert); GetCrimeIndex 0x00972740 and GetCrimeByIndex '
                    '0x009727C0 proven'},
    'Crime.layout': {
        'offset': 0x00, 'proof': 'CommonLibNV + decomp',
        'live': ('checked 2026-11-30: type steal, criminal player, target the stolen reference, witness Doc Mitchell,'
                 ' stolen Stimpak x1, owner DocMitchell (NPC), crime numbers 0/1; bGuardRespond +0x2C read true with '
                 'no guards present'),
        'evidence': 'Crime.h 0x3C: type +4, target +8, criminal +0x0C, reported +0x10, witnesses list +0x1C '
                    '(Crime::IsActorInList 0x009EB9A0), guards responding +0x2C, enemy factions +0x38'},
    'ProcessLists::FindCrime': {
        'address': 0x00972570, 'proof': 'decomp name', 'use': 'none (not called)',
        'live': ('not called (nothing to check)'),
        'evidence': 'decomp processlists.cpp; fnv_reaction crimes walks the lists instead'},
    'ExtraPlayerCrimeList.crimes': {
        'offset': 0x0C, 'proof': 'proven',
        'live': ('checked 2026-11-30: Doc Mitchell after the thefts: count 2, steal x2, and fnv_reaction '
                 'angryWithPlayerFromCrime true'),
        'evidence': 'extra type 0x35, list pointer +0x0C (ExtraDataList::GetPlayerCrimeList 0x0041CF00 proven)'},
    'CombatPlanner::ExpandNode': {
        'address': 0x009950C0, 'proof': 'class proven, decomp name', 'use': 'hook (observe)',
        'live': ('checked 2026-11-30: hooked during a Doc vs player fight: 323 nodes, 155 dead ends, costs 0..1.6, '
                 'combat went on (attack ranged); rows stop when the fight ends; hook removed. The planner (ecx) is a'
                 ' temporary object: its +0x2058 owner is stale by read time (read 0x3F34D5F9), so rows are not '
                 'attributed to an actor'),
        'evidence': 'decomp combatplanner.cpp: thiscall (node, out) -> bool; node cost +0, user data +8; planner '
                    'owner +0x2058'},
    'CombatManager.pointer': {
        'address': 0x011F1958, 'proof': 'decomp',
        'live': ('checked 2026-11-30: a CombatManager with one group during the fight; before any fight 0 groups'),
        'evidence': 'decomp combatstate.cpp DAT_011f1958 then +0x14 threat map; groups +0, threat map +0x14, cover '
                    'map +0x18 (combatmanager_types_CombatManager.h)'},
    'CombatThreat.layout': {
        'offset': 0x00, 'proof': 'CommonLibNV',
        'live': ('checked 2026-11-30: player.fireweapon WeapGrenadeFrag: one GrenadeProjectile Frag Grenade, radius '
                 '881.8, damage 125, start/end 769.03/772.53, Doc 106 units away, inside'),
        'evidence': 'CombatThreat.h: ref +0, radius +4, start +8, end +0x0C, damage +0x10; the map is a NiTMap'},
    'CombatGroup.strategy': {
        'offset': 0x28, 'proof': 'CommonLibNV',
        'live': ('partly 2026-11-30: one-member group had no strategy (pointer 0, strategy none); members 1, targets '
                 '1, strengths read; a group with a strategy was not reached'),
        'evidence': 'CombatGroup.h strategy +0x28 (type +4: 0 fall back, 1 advance, 2 flank, 3 ambush), forced '
                    '+0x2C, strengths +0xC0 and +0xC8'},
    'FollowerBarks.queue': {
        'address': 0x011E0098, 'proof': 'decomp',
        'live': ('checked 2026-11-30: Doc as teammate, DamageAV Health 50 (15 of 65): one entry speaker Doc, major '
                 'health warning, two GetTickCount deadlines'),
        'evidence': 'decomp followerbarks.cpp UpdateBarks 0x008D5BC0 walks it; entry {speaker, type, two tick '
                    'deadlines} (CommonLibNV)'},
    'FollowerBarkEntry::Trigger': {
        'address': 0x008D6050, 'proof': 'probable', 'use': 'none (trigger dropped, fix round 1)',
        'live': ('not used (trigger dropped, fix round 1)'),
        'evidence': 'CommonLibNV Offsets.h Trigger 0x4D6050; fnvsym review:community-187; its callers queue and '
                    'delete the entry, so no bridge-made entry is passed to it'},
    'PlayerCharacter.teammates': {
        'offset': 0x5FC, 'proof': 'CommonLibNV',
        'live': ('checked 2026-11-30: SetPlayerTeammate 1 on Doc: teammates [Doc], count 1; after SetPlayerTeammate '
                 '0: [] and 0'),
        'evidence': 'PlayerCharacter.h pListOfTeammates +0x5FC, iTeammateCount +0xD68'},
    'ProcessLists.levels': {
        'address': 0x011E0E80, 'proof': 'decomp',
        'live': ('checked 2026-11-30: 1 high (Doc) = CountHighActors 0x0096BC50 (1), 2071 low; processLevel equals '
                 'list on all 248 rows read. The alive list +0x80 is empty after a coc start (rebuilt only on save '
                 'load)'),
        'evidence': 'object array base +0x08, head indices +0x14, tail indices +0x24 (processlists_ProcessArray.h), '
                    'alive actor list +0x80'},
    'VATS.singleton': {
        'address': 0x011F2250, 'proof': 'proven user',
        'live': ('partly 2026-11-30: outside VATS mode 0 (none), 0 commands. VATS could not be opened (injected input'
                 ' does not open it), so the queue layout is unchecked'),
        'evidence': 'VATS::ClearCommandList 0x009CA410 (proven) runs on it; command list +0, mode +8 (decomp static '
                    'asserts); VATS_COMMAND 0x28 (CommonLibNV)'},
}
FACTS.update(GAMEPLAY_FACTS)
# ---- task 5 (nt-render): fnv_render sky / imagespace_state / lighting, fnv_visibility fade / draw, fnv_menu
# bindings (fnv_render_state.py). proof: the fnvsym status of a function (fnvsym proofs/verified.csv), or 'layout'
# for a decomp header layout or a data address read from the disassembly. live: settled by
# bridge/docs/history/livecheck-nt-render.md (run 2026-11-30).
RENDER_STATE_FACTS = {
    'Sky.pInstance': {'address': 0x011CCB78, 'proof': 'layout', 'live': '2026-11-30 passed: read live outdoors (mode full) and in interiors (mode interior)',
                      'evidence': 'Sky::GetInstance 0x0046DD00 (decomp name, not in fnvsym) cmp [0x011CCB78],0; '
                                  'allocates 0x138 = sizeof(Sky); read, never called'},
    'Sky.weather': {'offset': 0x0C, 'proof': 'layout', 'live': '2026-11-30 passed: sw blended previous -> current; fw sets previous null, no override; "sw <id> 1" sets the override +0x1C, ReleaseWeatherOverride clears it',
                    'evidence': 'sky_SkyMatch.h: +0x0C climate, +0x10 region weather, +0x14 previous, +0x18 queued, '
                                '+0x1C override (Sky::ForceWeather 0x0063D0E0, proven, writes them)'},
    'Sky.blend': {'offset': 0xF4, 'proof': 'layout', 'live': '2026-11-30 passed, layout corrected: +0xEC is the game hour (matched GameHour 12.90), +0xF0 the hour of the last weather change, blend = (hour - change) / transition (FUN_0063D1D0, 0 -> 50% over 21 s after sw); +0xE8 a blended fog power; real fog start/end are the ShadowSceneNode fog property',
                  'evidence': 'sky_SkyMatch.h m_fWeatherBlend; +0xCC/+0xD0 current/target blend, +0xE4/+0xE8/+0xEC '
                              'fog near/power/far, +0x100 weather fade, +0x11C..+0x128 weather IMOD instances'},
    'Sky.mode': {'offset': 0xF8, 'proof': 'proven', 'live': '2026-11-30 passed: full outdoors, interior in Doc Mitchell\'s house',
                 'evidence': 'Sky::GetMode 0x00476C90 (proven) returns this+0xF8'},
    'TESClimate.weatherList': {'offset': 0x30, 'proof': 'layout', 'live': '2026-11-30 passed: NVDefaultClimate listed Clear 100, ClearNight 100 with global VNight',
                               'evidence': 'tesclimate_types.h; WeatherEntry {weather, chance, global} 12 bytes'},
    'TESRegion.dataList': {'offset': 0x18, 'proof': 'layout', 'live': '2026-11-30 passed: cell regions listed (vMapCanSupportPCHere and others; none with weathers)',
                           'evidence': 'tesregion_TESRegion.h: +0x18 data list, +0x24 weather, +0x28 chance; '
                                       'TESRegionDataWeather +0x08 weather list; cell ExtraRegionList (0x04) +0x0C'},
    'TESObjectCELL.extraHead': {'offset': 0x2C, 'proof': 'layout', 'live': '2026-11-30 passed: the region list was found through it in exterior cells',
                                'evidence': 'cell extra data list at +0x28 (xNVSE TESObjectCELL), head at +4'},
    'TES.imageSpaceInstances': {'address': 0x011DEA10, 'offset': 0x6C, 'proof': 'layout', 'live': '2026-11-30 passed: weather IMOD rows and a CatEyeISFX row appeared and left with rimod',
                                'evidence': 'SaveImageSpaceModifierInstances 0x0084CF30 (decomp) reads [0x011DEA10] '
                                            'and FUN_0043B5D0 returns this+0x6C'},
    'ImageSpaceModifierInstance.layout': {'offset': 0x0C, 'proof': 'class proven', 'live': '2026-11-30 passed: CatEyeISFX strength 1.0, age 0 -> 0.14 growing; weather IMOD strengths shifted during a weather change',
                                          'evidence': 'imagespacemodifierinstance.cpp: +0x0C strength, +0x10 target, '
                                                      '+0x14 start, +0x18 flags; Form +0x1C modifier, +0x20 from, '
                                                      '+0x24 blend (IsExpired 0x005297B0 reads +0x1C, +0x14)'},
    'ImageSpaceModifierInstance.time': {'address': 0x011C96FC, 'proof': 'layout', 'live': '2026-11-30 passed: ages grew with real time',
                                        'evidence': 'TESImageSpaceModifier::GetTickCount 0x00529990 (fnvsym probable) returns it'},
    'ImageSpaceManager.instance': {'address': 0x011F91AC, 'proof': 'layout', 'live': '2026-11-30 passed for the effect array and floats (finite); the +0x04 byte is not "active": IsActive is virtual (vtable +0x18) per effect and the byte was 0 on every effect, so activeEffects is null with a reason',
                                   'evidence': 'BSShaderManager::GetSceneDepthRenderedTexture 0x00B4F530 uses it; '
                                               'effect array m_pBase +0x08, max +0x0C, effect active +0x04 '
                                               '(IsEffectActive 0x00B8B390, decomp name); floats +0x258..+0x2F0'},
    'ShadowSceneLight.litGeometry': {'offset': 0xE0, 'proof': 'layout', 'live': '2026-11-30 passed: 27 lights listed in an interior, lightsRef rows correct once the walk is one read scope (it took 5.6 s and gave stale rows when paced per frame)',
                                     'evidence': 'ShadowSceneLight::AddGeometry 0x00B9F480 (decomp) kGeomList; +0xEC '
                                                 'shadow flag counted by AppendLightStats 0x00B5C7D0 (decomp)'},
    'ShadowSceneNode.fog': {'offset': 0x134, 'proof': 'layout', 'live': '2026-11-30 passed: fog start/end/color read live, used by sky and lighting',
                            'evidence': 'shadowscenenode_fog_decls.h; BSFogProperty +0x2C start, +0x30 end, +0x54 '
                                        'color, +0x60 alpha'},
    'ShadowSceneNode.CalculateLightingAtPoint': {'address': 0x00B5B4D0, 'proof': 'decomp name', 'live': '2026-11-30 passed: total 1.39 near lamps, 0.33 in a dark spot, 1.063 twice at one point; no crash',
                                                 'evidence': 'shadowscenenode.cpp; thiscall (NiPoint3 by value, int&, '
                                                             'float&, float&, NiLight*) -> float; called only with '
                                                             'allow_unproven (guarded)'},
    'BSFadeNode.layout': {'offset': 0xAC, 'proof': 'layout', 'live': '2026-11-30 passed: near/far/current read on a placed tin can; +0xC8 is the frame the culler last visited (stale out of view)',
                          'evidence': 'interface_rebase_BSFadeNode.h: +0xAC near, +0xB0 far, +0xB4 last, +0xB8 '
                                      'current, +0xC4 LOD mult type, +0xC8 frame, +0xCC ref, +0xD4 rooms, +0xDC portals'},
    'BSFadeNode.IsVisible': {'address': 0x005AA8C0, 'proof': 'proven', 'live': '2026-11-30 passed: visibleNow agreed with the stored fade on the can and a door',
                             'evidence': 'flags +0x30 & 0x8000 or [0x011AD7B4]==0 or current fade +0xB8 > the float at 0x01012060 '
                                         '(disassembly); the rule fade reports, not called'},
    'BSFadeNode.globals': {'address': 0x011AD7B4, 'proof': 'proven', 'live': '2026-11-30 passed: multipliers for items, objects and actors all 15.0; 0x011AD7EC fade-in threshold, 0x011AD7F0 minimum alpha, 0x011AD7F4 distance scale read live',
                           'evidence': 'GetFadeEnabled 0x0054F4B0 (proven) byte; 0x011AD7B8 float[11] multipliers '
                                       '(GetFadeOutMultiplier 0x007D1D00), 0x011AD7F4 distance scale (1.0), 0x011AD7F0 '
                                       'minimum alpha (0.3), from Fade::UpdateFade 0x00B4EB10 (decomp)'},
    'NiCamera.lodAdjust': {'offset': 0x110, 'proof': 'layout', 'live': '2026-11-30 passed: read live, used by the fade rule',
                           'evidence': 'IsWithinFadeDistance 0x00B4E030 (decomp) reads camera +0x110'},
    'BSFadeNode.fadeRule': {'address': 0x00B4EB10, 'proof': 'decomp name', 'live': '2026-11-30 corrected: UpdateFade has one caller (TESObjectCELL::AttachReference3D, attach only); the per-frame rule is the cull visit 0x00B4E490 (bsfadenode.cpp:951, no 2600 clamp, no early return for types 1/4/5). Walk with a tin can (items 500/1000 x15): visited every frame at fade 1.0 to 11,880 units as predicted; not visited past 13,880 (stale)',
                            'evidence': 'fnv_decomp src/bsshader/bsfadenode.cpp Fade::UpdateFade: multiplier 1.0 '
                                        'unless 0 < type < 11 (632); type 6 zeroes (634); type 10 returns (641); far '
                                        '> 2600 clamps far 2600 / near 1300 (643); types 1/4/5/6 return before the '
                                        'distance test (656); far test (670), minimum alpha (676), multiplier 0 '
                                        '(680), alpha 1.0 (689). IsWithinFadeDistance 0x00B4E030: type 9 false (729). '
                                        'Modelled by fnv_visibility fade predictedFade, not called'},
    'BSFadeNode.visibleThreshold': {'address': 0x01012060, 'proof': 'layout', 'live': '2026-11-30 passed: read live',
                                    'evidence': 'BSFadeNode::IsVisible 0x005AA8C0 (proven) compares the current fade '
                                                'with this float (fallout_shared/tesscript.cpp:2127)'},
    'draw.BSCullingProcess::AppendVirtual': {'address': 0x00C4F1D0, 'proof': 'proven', 'live': '2026-11-30 passed: about 2 calls a frame for the player; filter on argument 0 works; hooks removed by the same call',
                                             'evidence': 'watch hook filtered on stack argument 0 (the geometry)'},
    'draw.NiDX9Renderer::Do_RenderShapeAlt': {'address': 0x00E745A0, 'proof': 'proven', 'live': '2026-11-30 not used: about one call a frame, all from FUN_00A74600, 0 for the visible player\'s shapes; not the per-shape draw, so no longer a stage',
                                              'evidence': 'watch hook filtered on stack argument 0 (the shape)'},
    'draw.ShaderPassList::Add': {'address': 0x00BA9EE0, 'proof': 'decomp name', 'live': '2026-11-30 passed: per shape (8 passes a frame for the player); queued 301/301 frames, fps 60.2 -> 59.1 while hooked -> 59.4 after; hooks removed',
                                 'evidence': 'bsshaderproperty.cpp (geometry, pass enum, ...); hooked only with '
                                             'allow_unproven'},
    'draw.defaultNormalMap': {'address': 0x011F9510, 'proof': 'layout', 'live': '2026-11-30 partly: fallbackNormalMap false seen; not settled with a mesh missing its normal map',
                              'evidence': 'EnsureNormalMap 0x00B68D30 (decomp): [[prop+0xB0]] == 0 -> SetNormalMap '
                                          'with [0x011F9510]'},
    'Tile.Value.actions': {'offset': 0x10, 'proof': 'layout', 'live': '2026-11-30 passed: HK_Item_7 x decoded as 320 - 60 = 260; op codes 2000..2023 match the exe strings, 2024/2025 are lparen/rparen whose constant is the group operator',
                           'evidence': 'tile.cpp AppendFloatAction / RemoveFromReactions use Value+0x10; Tile::Action '
                                       'type +4 (2000..2025), next +8, operand +0xC (FloatAction value, RefValueAction '
                                       'value pointer)'},
    'Tile.reactionMap': {'address': 0x011F3358, 'proof': 'layout', 'live': '2026-11-30 passed: BSMap size +4 (37), buckets +8, count +0xC (~6,743); bucket = key % size (hash 0x00A0D260); chains ~180 items; hotkey_selector width read by HK_Item x',
                         'evidence': 'RemoveFromReactions 0x00A09200 (decomp): key = referenced Value pointer, value = '
                                     'list {Value, next}; bucket = key modulo size (assumed)'},
    'Tile.fadeList': {'address': 0x011F3348, 'proof': 'layout', 'live': '2026-11-30 passed: HUDMainMenu/Messages/message_bracket alpha 0 -> 255 over 0.35 s after an additem',
                      'evidence': 'tile.cpp 0x00A07ED0 / 0x00A07FC0 (decomp): item {from, to, start ms, duration, '
                                  'trait, tile, type}'},
}
FACTS.update(RENDER_STATE_FACTS)
# ---- task 1 (nt-path-read): pathing read and draw (fnv_navmesh, fnv_render navmesh toggles, fnv_pathing reasons) ----
# proof: the fnvsym status of the function (verified.csv), or for a layout where it comes from. live: 'pending' until
# the live check in docs/history/livecheck-nt-path-read.md settles it.
def _pf(evidence, proof, address=None, offset=None):
    fact = {'evidence': evidence, 'proof': proof, 'live': 'pending'}
    if address is not None:
        fact['address'] = address
    if offset is not None:
        fact['offset'] = offset
    return fact


PATHING_FACTS = {
    # R2 draws
    'Cmd_ToggleNavMesh_Execute': _pf('console ToggleNavMesh, arg 0-6 (tesscriptfunctions.cpp)', 'proven', 0x005BCFE0),
    'navmesh_draw_flag': _pf('set true by ToggleNavMesh while the draw is on (DAT_011d6ec4)', 'decomp', 0x011D6EC4),
    'Cmd_TogglePathingInfoFunction_Execute': _pf('console TogglePathingInfoFunction (record 0x011900F0)', 'proven',
                                                 0x005BD3C0),
    'pathing_info_flag': _pf('flipped by TogglePathingInfoFunction (DAT_011d73cc)', 'decomp', 0x011D73CC),
    'NavMeshObstacleManager::GetInstance': _pf('commonlibnv Offsets 0x2C0720; decomp static kInstance', 'unproven',
                                               0x006C0720),
    'NavMeshObstacleManager::DrawObstacles': _pf('commonlibnv Offsets 0x2C5460; decomp DebugObstacleManager::SetEnabled',
                                                 'unproven', 0x006C5460),
    'NavMeshObstacleManager.bDrawObstacles': _pf('commonlibnv; decomp SetEnabled writes enabled at +0x198', 'layout',
                                                 offset=0x198),
    'NavMeshObstacleManager.FormIDMap': _pf('commonlibnv NiTMap<form id, ReferenceObstacleArray>', 'layout',
                                            offset=0x1C),
    # R6 / R34 navmesh
    'TESObjectCELL.navMeshArray': _pf('xNVSE STATIC_ASSERT navmeshes 0x064; commonlibnv pNavMeshes', 'layout',
                                      offset=0x64),
    'NavMesh.layout': _pf('decomp FNV_STATIC_ASSERT sizeof 264: cell +0x24, vertices +0x28, triangles +0x38, edge info '
                          '+0x48, door portals +0x58, closed doors +0x68, obstacle map +0xE0, avoid nodes +0xF4, info '
                          '+0x104', 'layout'),
    'NavMeshTriangle.layout': _pf('16 bytes: vertices[3], neighbours[3], flags; edge i link bit 1<<i, cover 6 bits '
                                  'per edge from bit 16, 0x20 skipped, 0x1000 closed door', 'layout'),
    'NavMeshTriangle::EdgeHasExtraInfo': _pf('flag bit = edge index; then neighbour indexes edge extra info',
                                             'proven', 0x0068F1D0),
    'NavMeshTriangle::GetEdgeCoverData': _pf('bits >> (edge*6+16): level & 15, left 16, right 32', 'proven',
                                             0x00691040),
    'NavMesh::FindTriangleForLocation': _pf('thiscall (const NiPoint3*, filter 0) -> ushort, 0xFFFF none', 'proven',
                                            0x00696A50),
    'NavMeshInfo.layout': _pf('flags +0x08 (0x10 disabled), doors +0x44, navmesh +0x54, sizeof 92', 'layout'),
    'NavMeshInfo::GetDisabled': _pf('flags +8 & 0x10', 'proven', 0x0068F320),
    'NavMeshStaticAvoidNode.layout': _pf('40 bytes: position, vector, radius, cost, type, triangle +0x24', 'layout'),
    'NiTMap.layout': _pf('hash size +4, buckets +8, count +0xC; item next, key, value', 'layout'),
    # R7 richer reasons
    'DetailedActorPathHandler.doorState': _pf('DoorHandler::UpdateDoorState 0x009E20C0 (decomp only): 0 idle, 1 '
                                              'waiting, 2 refused; door at +0xD8', 'decomp', offset=0xD4),
    'ActorMover.doorFormId': _pf('UpdateDoorState reads mover->doorID', 'decomp', offset=0x2C),
    'DetailedActorPathHandler.avoidDetect': _pf('PrintCurrentStatus 0x009E8B50 prints it as ":detect %f"', 'proven',
                                                offset=0x78),
    'PathingRequest.goalZTolerance': _pf('the goal Z check before the "goal Z difference" warning '
                                         '(GetSmoothingRandomness 0x0051B860)', 'decomp', offset=0x70),
    'PathingRequest::CreateRequestForType': _pf('request class per type 0-8', 'unproven', 0x006E2F80),
    # R26 door
    'TESObjectDOOR.flags': _pf('cFlags after the three sounds (decomp class order, xNVSE 0x78/0x7C); minimal use '
                               '0x08 (IsMinimalUse 0x00518000 proven)', 'layout', offset=0x84),
    'Cmd_CalcLowPathToPoint_Execute': _pf('per door -Locked, -Disabled, -MinUse', 'proven', 0x005C25F0),
    # R27 virtual
    'VirtualActorPathHandler.layout': _pf('decomp FNV_STATIC_ASSERT: index +0x14, +0x18, +0x1C', 'layout'),
    'LowProcess::RunProcessUpdate': _pf('teleport when neither cell is buffered or the player sleeps; not essential',
                                        'unproven', 0x009125B0),
    'TESActorBaseData.flags': _pf('base +0x30 + 4; essential 1<<1 (xNVSE GameForms.h)', 'layout', offset=0x34),
    # R33 obstacles
    'ObstacleData.layout': _pf('commonlibnv: parent array +0x08, box +0x40, aabb +0x58, active +0x74, navmeshes +0x78; '
                               'UpdateObstacleActiveStatus 0x006C3440 (proven) sets +0x74', 'layout'),
    'ReferenceObstacleArray.layout': _pf('commonlibnv: form id +0x08, obstacles +0x0C', 'layout'),
    # found by the live check (2026-11-30)
    'NavRender.xspNavRoot': _pf('the nav root node AddDrawOnlyNavMeshes 0x006A37A0 attaches each cell\'s draw to '
                                '(navmeshrender.cpp:841); nothing in the shipped game builds it', 'decomp',
                                0x011D6E5C),
    'NavMeshTriangle.doorPortalFlag': _pf('flag 0x400 on a door-portal triangle; NavMesh::LoadForm clears it with '
                                          'the NVDP entry when the door is missing', 'decomp'),
}
# Live check 2026-11-30 (docs/history/livecheck-nt-path-read.md; report live-1-report.md): Prospector Saloon and
# Goodsprings. A fact the check could not reach stays 'pending' with the reason.
_PATHING_LIVE = {
    'Cmd_ToggleNavMesh_Execute': '2026-11-30 failed: crashes the shipped game (nav root 0x011D6E5C null, access '
                                 'violation in AddDrawOnlyNavMeshes 0x006A38B9); fnv_render refuses it while the root '
                                 'is null (NOT_AVAILABLE)',
    'navmesh_draw_flag': 'pending (2026-11-30: ToggleNavMesh cannot run in the shipped game; the flag read 0)',
    'Cmd_TogglePathingInfoFunction_Execute': '2026-11-30 passed: the long console name is accepted, flag 0 -> 1 -> 0',
    'pathing_info_flag': '2026-11-30 passed: 0x011D73CC flipped 0 -> 1 -> 0 by two toggles',
    'NavMeshObstacleManager::GetInstance': '2026-11-30 passed: guarded call returned 0x011D71E0; its FormIDMap '
                                           'listed the Goodsprings gate 0010757E with active obstacles',
    'NavMeshObstacleManager::DrawObstacles': '2026-11-30 passed: guarded call, no fault; a magenta box appeared on '
                                             'the gate 0010757E (fnv_photo)',
    'NavMeshObstacleManager.bDrawObstacles': '2026-11-30 passed: +0x198 read 0 -> 1 -> 0 with DrawObstacles(1/0)',
    'NavMeshObstacleManager.FormIDMap': '2026-11-30 passed: the gate is registered with active obstacles; a placed '
                                        'CrateLarge01 and TinCan01 are not (statics are no obstacles)',
    'TESObjectCELL.navMeshArray': '2026-11-30 passed: the saloon lists 0011EBC9 and 0010A1DA (4 and 115 triangles, '
                                  'matching the NAVM records), Goodsprings 17 meshes',
    'NavMesh.layout': '2026-11-30 passed: vertex/triangle counts match NVVX/NVTR (105/115); FindTriangleForLocation '
                      'agreed at 40/40 saloon and 18/18 Goodsprings points; closed doors +0x68 = 00107C77 on '
                      'triangles 16, 32. The door portal array (+0x58) was empty on 0010A1DA although NVDP has 3 '
                      'entries: portals are also taken from the NavMeshInfo doors and flag 0x400',
    'NavMeshTriangle.layout': '2026-11-30 passed: neighbours checked both ways (42 <-> 40), cover levels 1-11 read '
                              'in Goodsprings, 0x1000 on the closed-door triangles 16 and 32',
    'NavMeshTriangle::EdgeHasExtraInfo': '2026-11-30 passed: border edges at y 0 link type portal to NavMeshInfo '
                                         '0x3E020A10 (navmesh 0017B651) triangle 229, which is the triangle across '
                                         'the border',
    'NavMeshTriangle::GetEdgeCoverData': '2026-11-30 passed: Goodsprings cover rows with levels 1, 5, 6 and 11 '
                                         'beside buildings; none in the saloon (no cover in its NVTR)',
    'NavMesh::FindTriangleForLocation': '2026-11-30 passed: guarded calls agree everywhere once the lookup uses the '
                                        'engine window (point at most 64 over the triangle, double 0x010240C0 = '
                                        '64.0, and 180 under); with +-512 9 of 38 outdoor points disagreed',
    'NavMeshInfo.layout': '2026-11-30 passed: flags +0x08 0x20 -> 0x30 with DisableNavMesh, doors +0x44 (3 door refs '
                          'on 0010A1DA), navmesh pointer +0x54',
    'NavMeshInfo::GetDisabled': '2026-11-30 passed: DisableNavMesh 0011EBC9 -> disabled true, EnableNavMesh -> false',
    'NavMeshStaticAvoidNode.layout': 'pending (2026-11-30: no cell with static avoid nodes found; the 0010A1DA count '
                                     'at +0xF4 changed 0 -> 1 at run time, so the array may not be static only)',
    'NiTMap.layout': '2026-11-30 passed: the obstacle maps of 00177F70 and 00177F72 gave the two gates, 9 triangles '
                     'each, around a hole under the gate',
    'DetailedActorPathHandler.doorState': 'pending (2026-11-30: goto through a locked or unlocked saloon door never '
                                          'reached the door handler: the path stayed "building" or the package took '
                                          'over; the state read 0 idle throughout)',
    'ActorMover.doorFormId': 'pending (2026-11-30: no NPC waited at a door, see doorState)',
    'DetailedActorPathHandler.avoidDetect': '2026-11-30 passed: 0.249 and 0.288 while the avoid state was OK, 0 '
                                            'otherwise (PrintCurrentStatus prints detect only then)',
    'PathingRequest.goalZTolerance': 'pending (2026-11-30: 180.0 read on a plain location request; the goal-Z '
                                     'failure could not be forced, the package replaced the goto goal)',
    'PathingRequest::CreateRequestForType': 'pending (2026-11-30: {0, location} seen on plain requests only; no '
                                            'flee request)',
    'TESObjectDOOR.flags': '2026-11-30 partly: +0x84 read 0 for RamshackleScrapDoor01 (FNAM flags empty), the sounds '
                           'at +0x78/+0x7C and the next object at +0x90; no minimal-use door found',
    'Cmd_CalcLowPathToPoint_Execute': '2026-11-30 passed as a reference: locked (via the linked door\'s lock), '
                                      'disabled navmesh and portal checks agree with GetLocked and DisableNavMesh',
    'VirtualActorPathHandler.layout': 'pending (2026-11-30: no low-process actor with a request found; Cass and '
                                      'Boone had none)',
    'LowProcess::RunProcessUpdate': 'pending (2026-11-30: no teleport seen)',
    'TESActorBaseData.flags': '2026-11-30 passed: essential from base +0x34 & 2 matched IsEssential for Hollis Webb '
                              '(1), Sunny Smiles, Easy Pete and Cass (0)',
    'ObstacleData.layout': '2026-11-30 passed: active +0x74 true, +0x58/+0x64 a min/max box around the gate (x '
                           '-73098..-72992, y 1271..1287, z 8703..8770), parent array gives its form id',
    'ReferenceObstacleArray.layout': '2026-11-30 passed: form id +0x08 named the gates 0010757E and 00107570',
    'NavRender.xspNavRoot': '2026-11-30 passed: read 0 in the saloon after launch; ToggleNavMesh crashed on it',
    'NavMeshTriangle.doorPortalFlag': '2026-11-30 passed: 0010A1DA triangles 34, 46 and 68 carry 0x400; giving each '
                                      'to the nearest NavMeshInfo door reproduced the NVDP pairs (00107C78, '
                                      '0010618E, 00108BC7) exactly',
}
for _name, _text in _PATHING_LIVE.items():
    PATHING_FACTS[_name]['live'] = _text
FACTS.update(PATHING_FACTS)
# ---- end task 1 ----
# fnv_pathing act actions (task 2, fnv_pathact.py): every function, offset and layout goto, record, route, compare and
# queue rely on. proof: fnvsym proofs/verified.csv status at the address ('decomp-name-only' = not in the CSV).
# live: 'pending' until the live check (docs/history/livecheck-nt-path-act.md) runs it in game.
PATH_ACT_FACTS = {
    'Actor::SetPathfindingGoal(pos)': {'address': 0x008B3690, 'proof': 'proven',
                                       'live': 'checked 2026-11-30: al 1 = accepted; the request destination equalled '
                                               'the goal and Sunny walked 700 units to it (interior world 0, exterior '
                                               'WastelandNV); a disabled NPC (no process) returned 0',
                                       'use': 'goto call',
                                       'evidence': 'thiscall (const NiPoint3*, cell, world, float radius, avoid), '
                                                   'ret 0x14; forwards to mover+0x190 0x009DBA50 and returns its al '
                                                   '(disasm)'},
    'Actor::SetPathfindingGoal(ref)': {'address': 0x008B36F0, 'proof': 'proven',
                                       'live': 'checked 2026-11-30: to=player gave a request to the player position; '
                                               'on a disabled NPC with no process it faulted on a null read (guarded), '
                                               'so goto now refuses NO_PROCESS first',
                                       'use': 'goto call',
                                       'evidence': 'thiscall (TESObjectREFR*, float radius, avoid), ret 0xC; '
                                                   'forwards to 0x009DBB10, which takes the ref cell/world and calls '
                                                   '0x009DBA50'},
    'ActorMover::SetGoal': {'address': 0x009DBA50, 'proof': 'proven',
                            'live': 'checked 2026-11-30: ecx mover (+0x28 named the actor), arg 0 snapshot = the goal, '
                                    'cell and world args, radius arg 3 (0 and 256 seen), al accepted; main thread',
                            'use': 'record hook',
                            'evidence': 'thiscall (pos*, cell, world, float radius, avoid); returns bool (request '
                                        'queued)'},
    'ActorMover::SetGoalAndAngle': {'address': 0x009DBB60, 'proof': 'proven',
                                    'live': 'checked 2026-11-30: package goals of Hollis Webb came through it '
                                            '(goal_angle rows with a plausible goal)',
                                    'use': 'record hook',
                                    'evidence': 'thiscall (pos*, cell, world, float angle, float radius, avoid)'},
    'PathBuilder::BuildDetailedPath': {'address': 0x006CA0E0, 'proof': 'proven',
                                       'live': 'checked 2026-11-30, layout corrected: ecx is the PathBuilder (+4 its '
                                               'PathingSolution); both stack args were 0 on every call (callers '
                                               'push 0 and their own arg), so there is no Actor* argument; it runs '
                                               'on the pathing task threads (several thread ids, never the main '
                                               'thread), each record times one build (0.03 to 2.2 ms); the actor is '
                                               'the goal set just before it (within 0.2 ms)',
                                       'use': 'record/queue hook',
                                       'evidence': 'thiscall (this PathBuilder, arg0, arg1), ret 8, returns bool '
                                                   '(disasm: [ecx+4] cleared by 0x6C93A0, arg1 to '
                                                   'FindLoadedNodeIndices, arg0 to 0x6CA850)'},
    'Pathing::BuildPath': {'address': 0x006D0900, 'proof': 'decomp-name-only',
                           'live': 'checked 2026-11-30 (observed only): one call per build; snapshot origin = the '
                                   'actor position, destination = the goal; vtable 0x0106D030 (location request)',
                           'use': 'record hook, allow_unproven only',
                           'evidence': 'pathfind.cpp: cdecl (PathingRequest*, PathingSolution*), dispatch on request '
                                       'type'},
    'ActorMover::HandlePathResult': {'address': 0x009DC5E0, 'proof': 'decomp-name-only',
                                     'live': 'failed 2026-11-30: called every frame per moving actor with arg 0 = 0; '
                                             'no code 1 to 6 came in 12 builds (3 failed), so it gives no failure '
                                             'codes. No longer hooked',
                                     'use': 'none (was a record hook, allow_unproven only)',
                                     'evidence': 'actormover.cpp: thiscall (int code): 1-4 fail, 5-6 success'},
    'Cmd_CalcLowPathToPoint_Execute': {'address': 0x005C25F0, 'proof': 'proven',
                                       'live': 'checked 2026-11-30: saloon to the general store (2 doors, 3 segments), '
                                               'same room (1 segment), DLC refs and two locked saloon doors ("No Path '
                                               'found."), and the store navmesh disabled: the "Door %s (0x%08x) to '
                                               'Goal" line came with stack garbage (a 0x8A byte, 0x44) as its '
                                               'arguments, no crash with the skip hook; locks are not ignored with '
                                               '0 0 0',
                                       'use': 'route (console CalcLowPathToPoint 0 0 0 on the goal ref)',
                                       'evidence': 'command record 0x0118EF48: 3 integer params (ignore locks, allow '
                                                   'disabled doors, ignore min use); prints through PrintToConsole '
                                                   '0x00703C00 (proven); adds a temp debug line (TES::AddTempNode). '
                                                   'Its last-segment break line "... from Door %s (0x%08x) to Goal" '
                                                   'has no arguments: formatted by the game it reads a stack word as '
                                                   'char* and can fault (review I1), so route never lets the game '
                                                   'format: see PrintToConsole (route skip hook)'},
    'PrintToConsole (route skip hook)': {'address': 0x00703C00, 'proof': 'proven',
                                         'live': 'checked 2026-11-30: every line of the command came through the hook '
                                                 'with its return address inside the command body; skipped (console '
                                                 'still worked after, hook gone); the argumentless line is printed '
                                                 'with ? for its arguments',
                                         'use': 'route: hooked with action skip while the command runs; format '
                                                'pointer and 7 argument words recorded, 24 bytes of arg 3 snapshot '
                                                '(the door flags stack buffer); formatted in the bridge',
                                         'evidence': 'cdecl varargs (caller pops: skip pops 0); callers kept by '
                                                     'return address inside 0x005C25F0..0x005C341F (the command '
                                                     'body, its ret at 0x005C341F, disasm)'},
    'BuildPathWithDoors': {'address': 0x006D4F70, 'proof': 'decomp-name-only',
                           'live': 'seen 2026-11-30 only through the route command (never called by the tool)',
                           'use': 'called by the route command only, never by the tool'},
    'Actor.mover': {'offset': 0x190, 'proof': 'decomp', 'live': 'checked (fnv_pathing actor)'},
    'ActorMover.actor': {'offset': 0x28, 'proof': 'decomp',
                         'live': 'checked 2026-11-30: [mover+0x28] named the goto actor in every goal row',
                         'evidence': '0x009DBA50 pushes [mover+0x28] as SetupPathingRequest actor (disasm)'},
    'TESObjectREFR.position': {'offset': 0x30, 'proof': 'decomp', 'live': 'checked (fnv_place)'},
    'TESObjectREFR.parentCell': {'offset': 0x40, 'proof': 'decomp',
                                 'live': 'checked 2026-11-30: the goal cell arg equalled the cell SetGoal recorded',
                                 'evidence': 'getter 0x008D6F30 reads [this+0x40]'},
    'TESObjectCELL.interiorFlag': {'offset': 0x24, 'proof': 'decomp',
                                   'live': 'checked 2026-11-30: the saloon gave world 0, Goodsprings outside a world',
                                   'evidence': 'IsInterior 0x00425FD0: byte [this+0x24] & 1'},
    'TESObjectCELL.worldSpace': {'offset': 0xC0, 'proof': 'decomp',
                                 'live': 'checked 2026-11-30: outside, the request world read back as WastelandNV '
                                         '000DA726',
                                 'evidence': '0x0054DDD0 reads [this+0xC0] for an exterior cell'},
    'PathingRequest snapshot': {'offset': 0x10, 'proof': 'decomp',
                                'live': 'checked 2026-11-30: origin = the actor position, destination = the goal '
                                        '(BuildPath rows)',
                                'evidence': 'origin position +0x10, destination position +0x38 (PathingLocation +4 at '
                                            '+0x0C / +0x34, as fnv_pathing actor reads them)'},
}
FACTS.update(PATH_ACT_FACTS)     # integration: like the other task blocks, so fnv_guide engine finds them
# Determinism and recording (fnv_wait_for settled, fnv_events timeline, fnv_replay verify, fnv_rng draws; task 3 of
# the 2026-11-30 tool build). Each entry: its fnvsym proof status (proofs/verified.csv, read 2026-11-30), the decomp
# evidence, and 'live': 'pending' until a check in the running game confirms it (docs/history/
# livecheck-nt-determinism.md says which check settles which entry). An unproven function here is hooked (observed)
# or read, never called.
PENDING = 'pending'
DETERMINISM_FACTS = {
    # ---- the random number generator (fnv_rng draws, fnv_replay verify)
    'MersenneTwister::GetRandomUInt': {
        'address': 0x00AA5230, 'proof': 'decomp name (not in verified.csv)',
        'evidence': 'bscore/bsrandom.cpp: the only code that advances mti and regenerates mt[] (its mag01 table '
                    'DAT_011ac3b0 is used nowhere else in the decomp); bound 0 returns 0 without a draw',
        'live': 'checked 2026-11-30: under the frame gate the index (mti) moved by exactly the counted calls over 1, '
                '10, 60 and 120 frames; over 300-600 frames it fell 1-5 short of about 50,000 (no bound-0 call: '
                'threads racing on the unlocked index)'},
    'MersenneTwister.mti': {'offset': 0x9C8, 'live': 'checked (fnv_rng reads and seeds it)',
                            'evidence': 'bscore/bsrandom.h: m_uiSeed, m_uiLastValue, mt[624], mti'},
    'BSRandom::QInstance': {'address': 0x00476C00, 'proof': 'proven', 'live': 'checked (fnv_rng)',
                            'evidence': 'bscore/bsrandom.inl: function-local static generator'},
    'second MersenneTwister pointer': {
        'address': 0x011C57F8, 'proof': 'decomp only',
        'evidence': 'bscore/bsrandom.inl 0x0049FEF0: a second generator made with new MersenneTwister; it draws '
                    'through the same 0x00AA5230 with another this',
        'live': 'checked 2026-11-30: no draws come from it (every recorded draw had this = the QInstance 0x011C4180; '
                'the object at the pointer, 0x14001F78, kept the same word at +0x9C8 over 600 frames)'},
    'RNG helpers that reach 0x00AA5230': {
        'evidence': 'engine map call graph: GetRandomUInt() 0x00476BE0 (probable) calls it with bound 0xFFFFFFFF; '
                    'Float 0x00476B90 and Float0To1 0x004DFF60 (both probable) call 0x00476BE0; RandomFloat '
                    '0x00476B70, RandomFloat0To1 0x005C5420, RandomBoolean 0x004DFF00 and Bool 0x004DFF20 go through '
                    'them; BSRandom::Int 0x00944480 (proven) calls it directly, GetRandomNumberInRange 0x00944460 '
                    'through Int. No inlined copy found',
        'live': 'checked 2026-11-30: all nine were seen on the stack of counted draws; three more wrappers seen live '
                'were added to RNG_HELPERS: 0x00487F50 (decomp "DialogueRandom", the leveled-list GetRandomUInt '
                'wrapper), 0x004DFEC0, 0x0062E910'},
    'CRT rand users (not the Mersenne Twister)': {
        'live': PENDING,
        'evidence': 'the decomp calls the C runtime rand() in 19 files, among them the dialogue response choice '
                    '0x0061B440 (fallout_shared/testopic.cpp), the interface 0x00C5D320, particles and audio: those '
                    'draws are not counted by a hook on 0x00AA5230 and fnv_rng seed does not reset them'},
    # ---- run fingerprint (fnv_replay verify)
    'ProcessLists': {'address': 0x011E0E80, 'live': 'checked (fnv_memory heap counts)',
                     'evidence': 'MobileObjectProcessArray at +0x04 (decomp processlists_ProcessArray.h, static '
                                 'asserts): head indices +0x14, tail indices +0x24; level 0 = high '
                                 '(CountHighActors 0x0096BC50 proven)'},
    'ProcessLists object array': {'offset': 0x08,
                                  'evidence': 'NiTPrimitiveArray m_pBase at +0x04 of the array at ProcessLists+0x04',
                                  'live': 'checked 2026-11-30: replay snapshots listed the high-process Goodsprings '
                                          'actors (EasyPete 00104C80 and others) with positions'},
    'TESObjectREFR.position': {'offset': 0x30, 'live': 'checked (fnv_sampling player.x/y/z)',
                               'evidence': 'decomp TESObjectREFR m_kData.kLocation'},
    'Calendar globals': {'address': 0x011DE7B8, 'live': 'checked (fnv_time calendar)',
                         'evidence': 'TESGlobal* Year, Month, Day, Hour, DaysPassed, TimeScale; value at +0x24'},
    # ---- settled (fnv_wait_for settled)
    'IOManager in-flight count': {'address': 0x01202D98, 'offset': 0x18,
                                  'evidence': 'research note used by fnv_asset queue (not proven): 0 when idle',
                                  'live': 'checked 2026-11-30: 0 when idle, 1 during a coc to an interior, up to 6 '
                                          'during a coc to an exterior, 0 after; short 1-13 blips also while '
                                          'standing in Goodsprings'},
    'ModelLoader queued reference map': {
        'address': 0x011C3B3C, 'offset': 0x08, 'live': PENDING,
        'evidence': 'decomp magicmodelhiteffect_types_ModelLoader.h m_pQueuedReferenceMap +0x08 (QueueReference '
                    '0x00444850, proven, adds to it); its item count at +0x3C of the map is a guess (an '
                    'IncrementCount copy at 0x0089F560 keeps m_uiItemCount after 15 words), so settled reports it '
                    'and does not wait on it'},
    'TESObjectCELL.state': {'offset': 0x26, 'live': 'checked (fnv_cell_grid)',
                            'evidence': 'TESObjectCELL::GetState 0x00450FD0 (proven); 6 attached'},
    'TESObjectREFR::Get3D': {'vtableSlot': 116, 'address': 0x0043FCD0, 'proof': 'proven',
                             'evidence': 'verified.csv: own implementation in slot 116; PlayerCharacter overrides it '
                                         '(0x00950B60, proven); settled calls the slot of each reference',
                             'live': 'checked 2026-11-30: settled called slot 116 on 200 references after each coc, '
                                     'no fault, and no reference was left without 3D once settled'},
    'loading flag and menu mode': {'address': 0x011DA0C0, 'live': 'checked (fnv_wait_for loaded)',
                                   'evidence': 'fnv_time LOADED_TEXT'},
    'Havok simulation island active flag': {'live': 'not built',
                                            'evidence': 'class proven, offset unknown: settled does not test physics'},
    # ---- timeline hooks (fnv_events timeline); argument meaning from the decomp signatures
    'Cmd_SetStage_Execute': {'address': 0x005C7140, 'proof': 'proven',
                             'evidence': 'command args (params, data, this, container, script, locals, result, '
                                         'offset*): script = arg4, offset = *arg7',
                             'live': 'checked 2026-11-30: console setstage gave offset 4 and no script form; a '
                                     'fnv_run_script SetStage gave the temporary script (form id 0) and offset 31'},
    'TESQuest::SetStage': {'address': 0x0060D510, 'proof': 'probable (the decomp calls it IsStageComplete)',
                           'evidence': 'fallout_shared/tesquest.cpp: finds the stage, enables the '
                           'quest, raises the current stage, MarkDone; observed only',
                           'live': 'checked 2026-11-30: Cmd_SetStage_Execute called it with ecx = HelloQuest and arg '
                                   '0 = the stage (10, then 20), and it called TESQuest::SetEnabled; the decomp name '
                                   'IsStageComplete is wrong'},
    'TESQuest::SetEnabled': {'address': 0x0060C9C0, 'proof': 'proven',
                             'live': 'checked 2026-11-30: one row per stage set, ecx the quest, called from '
                                     '0x0060D510'},
    'TESQuest::SetCompleted': {'address': 0x0060CA30, 'proof': 'proven',
                               'live': 'checked 2026-11-30: console completequest HelloQuest gave one quest '
                                       'completed row, ecx the quest, caller Cmd_CompleteQuest_Execute'},
    'TESQuest::SetFailed': {'address': 0x0060CAF0, 'proof': 'proven', 'live': PENDING},
    'TESObjectREFR::Activate': {'address': 0x00573170, 'proof': 'proven',
                                'evidence': 'this = activated reference, arg0 = activator',
                                'live': 'checked 2026-11-30: fnv_input activate on a crate gave subject = the player '
                                        '(00000014), object = the crate, caller Cmd_Activate_Execute; NPC door use '
                                        'came from DoorPathHandler::UpdateDoorPath'},
    'BaseProcess::SetCurrentPackageAndTarget': {'address': 0x008D08B0, 'proof': 'class proven (decomp name)',
                                                'evidence': 'this = process, arg0 package, '
                                                'arg1 target; observed only',
                                                'live': 'checked 2026-11-30: rows from LowProcess::SelectNextPackage '
                                                        'with arg 0 a PACK form and arg 1 an actor'},
    'CombatController::CombatController': {'address': 0x0097D3A0, 'proof': 'proven', 'live': PENDING,
                                           'evidence': 'arg0 actor, arg2 package'},
    'CombatController::StopCombat': {'address': 0x0097F4D0, 'proof': 'proven', 'live': PENDING},
    'CombatController::SetTarget': {'address': 0x00980830, 'proof': 'proven', 'live': PENDING,
                                    'evidence': 'arg0 target; attacker at controller +0xBC (fnv_combat layout)'},
    'Actor::Kill': {'address': 0x0089D900, 'proof': 'probable',
                    'evidence': 'this = actor, arg0 = killer; observed only',
                    'live': 'checked 2026-11-30: console kill on a Goodsprings settler gave one death row, ecx the '
                            'actor, caller Cmd_KillActor_Execute'},
    'TESObjectCELL::AttachToWorld': {'address': 0x00552970, 'proof': 'proven',
                                     'live': 'checked 2026-11-30: a coc into GSGeneralStore attached the interior '
                                             '(caller TES::LoadInterior); the coc back attached 25 exterior cells '
                                             '(GridCellArray::AttachToWorld)'},
    'TESObjectCELL::Detach': {'address': 0x00552BD0, 'proof': 'proven',
                              'live': 'checked 2026-11-30: the coc into GSGeneralStore detached 25 exterior cells '
                                      '(TES::CullGridCells); leaving it detached the interior (TES::LeaveInterior)'},
    'Actor::InitiateDialogue': {'address': 0x008B2170, 'proof': 'proven',
                                'evidence': 'this = speaker, arg0 = the other actor',
                                'live': 'checked 2026-11-30: rows with this and arg 0 both actors, from '
                                        'Cmd_StartConversation_Execute and AI code'},
    'TESObjectREFR::SetParentCell': {'address': 0x00575BB0, 'proof': 'proven',
                                     'evidence': 'virtual (slot 138); the player overrides it (0x0094CAE0), so the '
                                                 'hook misses the player; called for every reference a cell loads, '
                                                 'so it is off by default',
                                     'live': 'checked 2026-11-30: rows from TESObjectCELL::AddReference while '
                                             'GSGeneralStore loaded, subject a reference, object the cell'},
    'hook cost per recorded call': {'evidence': 'fnv_script_profile notes about a microsecond per '
                                    'hooked call; the timeline uses 2 microseconds as its bound',
                                    'live': 'checked 2026-11-30: a record hook on ScriptRunner::EvaluateLine (about '
                                            '430 calls a frame) added 0.058-0.070 ms a frame to the script '
                                            'subsystems, 0.13-0.16 us a call: under the 2 us bound'},
}

FACTS.update(DETERMINISM_FACTS)     # final review M1: fnv_guide engine reads FACTS (TESObjectREFR.position: same offset)


def live_status(*keys):
    """The `live` line of a tool answer, read from FACTS: an answer never says pending for a fact the live check
    settled, and says pending again for one that is not (final review M2). A key not in FACTS counts as pending."""
    pending, partly = [], []
    for key in keys:
        live = str((FACTS.get(key) or {}).get('live') or 'pending').strip().lower()
        if live.startswith('pending'):
            pending.append(key)
        elif 'partly' in live[:25]:
            partly.append(key)
    if pending:
        text = 'pending for %s' % ', '.join(pending)
        if len(pending) < len(keys):
            text += '; the rest checked live'
    else:
        text = 'checked live' + ('; partly for %s' % ', '.join(partly) if partly else '')
    return text + ' (fnv_facts: %s)' % ', '.join(keys)
