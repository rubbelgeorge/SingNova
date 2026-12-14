function(configure_singstar_host)
    if(WIN32)
        if(NOT CMAKE_SIZEOF_VOID_P EQUAL 8 OR NOT CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
            message(FATAL_ERROR "Build with 64-bit clang-cl in a Windows developer shell.")
        endif()
    elseif(APPLE)
        # The PS4 code runs natively, so macOS needs an x86-64 build that runs under Rosetta 2.
        if(NOT ARCHITECTURE STREQUAL "x86_64")
            message(FATAL_ERROR "Build for macOS with -DCMAKE_OSX_ARCHITECTURES=x86_64 (see build-macos.sh).")
        endif()
    else()
        message(FATAL_ERROR "The SingStar host builds on Windows (build.ps1) and macOS (build-macos.sh).")
    endif()

    get_target_property(runtime_sources shadps4 SOURCES)
    list(FILTER runtime_sources EXCLUDE REGEX "(^|/)src/main\\.cpp$")
    set_property(TARGET shadps4 PROPERTY SOURCES "${runtime_sources}")
    target_sources(shadps4 PRIVATE
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src/main.cpp"
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src/hang_probe.cpp"
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src/cadence_probe.cpp"
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src/device_service.cpp"
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src/native_4k.cpp"
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src/classic_scoring.cpp"
        "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src/song_folders.cpp"
    )
    target_include_directories(shadps4 PRIVATE "${CMAKE_CURRENT_FUNCTION_LIST_DIR}/../src")
    set_target_properties(shadps4 PROPERTIES
        OUTPUT_NAME SingStarUltimateParty
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/bin"
    )
    file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/bin/user")

    # macOS: shadPS4 copies the Vulkan loader and the KosmicKrisp driver next to the build root and
    # looks for them next to the executable, which lives in bin/ here.
    if(APPLE AND NOT ENABLE_SYSTEM_VULKAN)
        foreach(vulkan_file libvulkan.dylib libvulkan_kosmickrisp.dylib kosmickrisp_mesa_icd.json)
            add_custom_command(TARGET shadps4 POST_BUILD
                COMMAND ${CMAKE_COMMAND} -E copy_if_different
                    "${CMAKE_BINARY_DIR}/${vulkan_file}" "$<TARGET_FILE_DIR:shadps4>/${vulkan_file}")
        endforeach()
    endif()
endfunction()

cmake_language(DEFER CALL configure_singstar_host)
